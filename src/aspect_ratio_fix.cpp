// Aspect-ratio fix via SafetyHook mid-hooks at pattern-scanned sites.
//
// The projection and scale sites feed the engine's aspect value through
// tanf(); multiplying that result by aspect * 9/16 makes both computations use
// the 16:9 reference instead of the real display aspect. The border site is a
// conditional jump that must always be taken.
#include "aspect_ratio_fix.h"
#include "main.h"
#include "utils.h"
#include "Hooking.Patterns.h"
#include <safetyhook.hpp>
#include <utility>

static volatile long g_aspect_installing;
static int g_aspect_installed;
static int g_aspect_attempts;
// MidHook is move-only. These live for the process lifetime; there is nothing
// to uninstall while the process is exiting.
static safetyhook::MidHook* g_projection_hook;
static safetyhook::MidHook* g_scale_hook;
static safetyhook::MidHook* g_border_hook;

// [this+0x104] is the display aspect ratio. The engine already called tanf()
// on the vertical FOV, so xmm0 is the value that must be scaled.
// 9/16 converts the aspect to the 16:9 reference the projection expects.
static void scale_projection(safetyhook::Context& ctx) {
    float aspect = *(const float*)(ctx.rsi + 0x104);
    ctx.xmm0.f32[0] = aspect_reference_tan(ctx.xmm0.f32[0], aspect);
}

// The original patch replaced `je` with `jmp`; setting ZF makes the hooked
// `je` branch unconditionally.
static void force_border_jump(safetyhook::Context& ctx) {
    ctx.rflags |= 0x40;
}

// The projection site loads 1.0 into xmm1 and then divides by the tan result.
// Context: vmovss xmm1,[1.0]; vdivss xmm2,xmm1,xmm0; vmulss xmm3,xmm2,[rsi+0x104].
static const char projection_pattern[] =
    "c5 fa 10 0d ? ? ? ? c5 f2 5e d0 c5 ea 59 9e 04 01 00 00";

// The scale site multiplies by the tan result and divides by the aspect.
static const char scale_pattern[] =
    "c5 fa 59 ee c5 52 5e 8e 04 01 00 00";

// Matches the cmp and the je at +4.
static const char border_pattern[] =
    "83 79 0c 00 74 4b 48 83 c1 0c e8 ? ? ? ? c5 fa 7e 46 20";

static unsigned char* find_site(const char* pattern, unsigned int* matches) {
    hook::pattern match(game_image_base(), pattern);
    unsigned int count = (unsigned int)match.size();
    *matches = count;
    return count == 1 ? match.get(0).get<unsigned char>() : 0;
}

static safetyhook::MidHook* make_hook(unsigned char* target, safetyhook::MidHookFn callback) {
    auto hook = safetyhook::MidHook::create((void*)target, callback, safetyhook::MidHook::StartDisabled);
    if (!hook) return 0;
    return new safetyhook::MidHook(std::move(*hook));
}

static int enable_hook(safetyhook::MidHook* hook) {
    return hook && hook->enable().has_value();
}

static void destroy_hooks(void) {
    delete g_projection_hook; g_projection_hook = 0;
    delete g_scale_hook; g_scale_hook = 0;
    delete g_border_hook; g_border_hook = 0;
}

// Log one line: the resolved RVAs on success, the search counts or the failed
// stage on a skip.
static void log_aspect_result(unsigned int pm, unsigned int sm, unsigned int bm,
                              const unsigned char* projection, const unsigned char* scale,
                              const unsigned char* border) {
    char line[192]; char* out = line;
    if (projection && scale && border) {
        out = append_str(out, "aspect: ok p=");
        out = append_hex(out, (ULONGLONG)(projection - (const unsigned char*)game_image_base()));
        out = append_str(out, " s=");
        out = append_hex(out, (ULONGLONG)(scale - (const unsigned char*)game_image_base()));
        out = append_str(out, " b=");
        out = append_hex(out, (ULONGLONG)(border - (const unsigned char*)game_image_base()));
    } else if (pm != 1 || sm != 1 || bm != 1) {
        out = append_str(out, "aspect: skipped (matches p="); out = append_dec(out, pm);
        out = append_str(out, " s="); out = append_dec(out, sm);
        out = append_str(out, " b="); out = append_dec(out, bm);
        *out++ = ')';
    } else {
        out = append_str(out, "aspect: skipped (hook creation failed)");
    }
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

static int install_aspect_hooks(void) {
    unsigned int pm = 0, sm = 0, bm = 0;
    unsigned char* projection = find_site(projection_pattern, &pm);
    unsigned char* scale = find_site(scale_pattern, &sm);
    unsigned char* border_match = find_site(border_pattern, &bm);
    if (pm != 1 || sm != 1 || bm != 1) {
        log_aspect_result(pm, sm, bm, 0, 0, 0);
        return 0;
    }
    unsigned char* border = border_match + 4;
    g_projection_hook = make_hook(projection, scale_projection);
    g_scale_hook = make_hook(scale, scale_projection);
    g_border_hook = make_hook(border, force_border_jump);
    if (!g_projection_hook || !g_scale_hook || !g_border_hook) {
        destroy_hooks();
        log_aspect_result(pm, sm, bm, 0, 0, 0);
        return 0;
    }
    // Create all three disabled, then enable together so a failure cannot
    // leave the projection and scale fixes out of sync.
    if (!enable_hook(g_projection_hook) || !enable_hook(g_scale_hook) || !enable_hook(g_border_hook)) {
        destroy_hooks();
        log_aspect_result(pm, sm, bm, 0, 0, 0);
        return 0;
    }
    log_aspect_result(pm, sm, bm, projection, scale, border);
    return 1;
}

// Retry once because a packer may decrypt the code after the first attempt.
void ensure_aspect_hooks(void) {
    if (__atomic_load_n(&g_aspect_installed, __ATOMIC_ACQUIRE)) return;
    if (!game_image_base()) return;
    // Another thread is installing. Decompression does not use the projection
    // sites, so there is nothing to wait for.
    if (__atomic_exchange_n(&g_aspect_installing, 1, __ATOMIC_ACQUIRE)) return;
    if (!g_aspect_installed && g_aspect_attempts < 2) {
        g_aspect_attempts++;
        if (install_aspect_hooks()) __atomic_store_n(&g_aspect_installed, 1, __ATOMIC_RELEASE);
    }
    __atomic_store_n(&g_aspect_installing, 0, __ATOMIC_RELEASE);
}
