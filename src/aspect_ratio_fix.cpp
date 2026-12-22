// Aspect-ratio fix via SafetyHook mid-hooks at pattern-scanned sites.
//
// The projection and scale sites feed the engine's aspect value through
// tanf(); multiplying that result by aspect * 9/16 makes both computations use
// the 16:9 reference instead of the real display aspect. The border site is a
// conditional jump that must always be taken.
//
// Only the render camera's aspect matches the window. Shadow, light, UI and
// reflection cameras carry their own aspect (a square shadow map is 1.0), so
// the tan sites are gated on the window aspect; otherwise their projections
// are corrupted. The engine's second "game camera", used by RT shadows and
// the denoiser, is kept at a hardcoded 16:9 and is moved to the window aspect
// so its projection agrees with the widened render projection.
#include "aspect_ratio_fix.h"
#include "main.h"
#include "utils.h"
#include "cinematic_watch.h"
#include "Hooking.Patterns.h"
#include <safetyhook.hpp>
#include <atomic>
#include <math.h>
#include <utility>

#ifndef DEBUG_BUILD
#define DEBUG_BUILD 0
#endif

static volatile long g_aspect_installing;
static int g_aspect_installed;
static int g_aspect_attempts;
// MidHook is move-only. These live for the process lifetime; there is nothing
// to uninstall while the process is exiting.
static safetyhook::MidHook* g_projection_hook;
static safetyhook::MidHook* g_scale_hook;
static safetyhook::MidHook* g_border_hook;
static safetyhook::MidHook* g_game_camera_hook;

// Window aspect cache. The hooks run on the render thread, so the window is
// polled on a timer instead of on every camera update: the cached window's
// client rect every 2 s, and a full desktop search only while no window is
// cached, the cached handle is gone, or its client rect cannot be read.
static std::atomic<float> g_screen_aspect;
static std::atomic<unsigned long long> g_screen_aspect_stamp;
static std::atomic<HWND> g_game_window;

// Search fast while the game has no window yet, then back off once found.
static const unsigned long long kSearchIntervalMs = 250;
static const unsigned long long kRefreshIntervalMs = 2000;

struct WindowAspect {
    DWORD pid;
    float aspect;
    unsigned int area;
    HWND window;
};

static BOOL CALLBACK find_game_window(HWND window, LPARAM param) {
    WindowAspect* search = (WindowAspect*)param;
    DWORD pid = 0;
    RECT rect;
    GetWindowThreadProcessId(window, &pid);
    if (pid != search->pid || !IsWindowVisible(window)) return TRUE;
    if (!GetClientRect(window, &rect) || rect.right <= 0 || rect.bottom <= 0) return TRUE;
    unsigned int area = (unsigned int)rect.right * (unsigned int)rect.bottom;
    if (area <= search->area) return TRUE;
    search->area = area;
    search->aspect = (float)rect.right / (float)rect.bottom;
    search->window = window;
    return TRUE;
}

// Re-read one known window. Returns 0 when it is hidden or has no client area.
static int read_window_aspect(HWND window, float* aspect) {
    RECT rect;
    if (!IsWindowVisible(window)) return 0;
    if (!GetClientRect(window, &rect) || rect.right <= 0 || rect.bottom <= 0) return 0;
    *aspect = (float)rect.right / (float)rect.bottom;
    return 1;
}

static float screen_aspect(void) {
    unsigned long long now = GetTickCount64();
    HWND window = g_game_window.load(std::memory_order_relaxed);
    unsigned long long interval = window ? kRefreshIntervalMs : kSearchIntervalMs;
    if (now - g_screen_aspect_stamp.load(std::memory_order_relaxed) >= interval) {
        g_screen_aspect_stamp.store(now, std::memory_order_relaxed);
        float aspect = 0.0f;
        if (window && !IsWindow(window)) window = 0;
        if (window) {
            // A hidden or zero-area window is treated as missing so the search runs again.
            if (!read_window_aspect(window, &aspect))
                g_game_window.store(0, std::memory_order_relaxed);
        } else {
            WindowAspect search = { GetCurrentProcessId(), 0.0f, 0, 0 };
            EnumWindows(find_game_window, (LPARAM)&search);
            g_game_window.store(search.window, std::memory_order_relaxed);
            aspect = search.aspect;
        }
        g_screen_aspect.store(aspect, std::memory_order_relaxed);
    }
    return g_screen_aspect.load(std::memory_order_relaxed);
}

// F9 toggles the aspect fix. RegisterHotKey needs no global hook chain and
// suppresses auto-repeat; the toggle thread only pumps WM_HOTKEY.
#define TOGGLE_HOTKEY_ID 0x5247
#ifndef MOD_NOREPEAT
#define MOD_NOREPEAT 0x4000
#endif

static int foreground_is_game(void) {
    HWND foreground = GetForegroundWindow();
    if (!foreground) return 0;
    DWORD pid = 0;
    GetWindowThreadProcessId(foreground, &pid);
    return pid == GetCurrentProcessId();
}

#if DEBUG_BUILD
static void log_f9_state(const char* what, int foreground_ok) {
    char line[192]; char* out = line;
    out = append_str(out, "aspect fix: F9 "); out = append_str(out, what);
    out = append_str(out, " fg=0x"); out = append_hex(out, (ULONGLONG)(ULONG_PTR)GetForegroundWindow());
    out = append_str(out, " cached=0x"); out = append_hex(out, (ULONGLONG)(ULONG_PTR)g_game_window.load(std::memory_order_relaxed));
    out = append_str(out, " fg_match="); out = append_dec(out, (ULONGLONG)foreground_ok);
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}
#endif

static void toggle_aspect(void) {
    // F9 flips the same flag the cinematic detection uses.
    int stock = cinematic_toggle_stock();
    log_line(stock
        ? "aspect fix: forced 16:9 by F9"
        : "aspect fix: ultrawide by F9");
}

static DWORD WINAPI toggle_thread(void*) {
    // WM_HOTKEY is delivered as a message to the installing thread, so create
    // its message queue first.
    MSG msg;
    PeekMessageW(&msg, 0, 0, 0, PM_NOREMOVE);
#if DEBUG_BUILD
    log_line("aspect fix: F9 toggle thread started");
#endif
    if (!RegisterHotKey(0, TOGGLE_HOTKEY_ID, MOD_NOREPEAT, VK_F9)) {
        DWORD err = GetLastError();
        char line[128]; char* out = line;
        out = append_str(out, "aspect fix: F9 hotkey registration failed err="); out = append_dec(out, err);
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
        return 0;
    }
#if DEBUG_BUILD
    log_line("aspect fix: F9 RegisterHotKey ok");
#endif
    while (GetMessageW(&msg, 0, 0, 0) > 0) {
        if (msg.message == WM_HOTKEY && msg.wParam == TOGGLE_HOTKEY_ID) {
            int foreground_ok = foreground_is_game();
#if DEBUG_BUILD
            log_f9_state("WM_HOTKEY", foreground_ok);
#endif
            if (foreground_ok) {
                toggle_aspect();
            } else {
#if DEBUG_BUILD
                log_f9_state("WM_HOTKEY ignored: not game foreground", 0);
#endif
            }
        }
    }
#if DEBUG_BUILD
    log_line("aspect fix: F9 toggle thread message loop ended");
#endif
    return 0;
}

void start_aspect_toggle_hotkey(void) {
    static int started;
    if (__atomic_exchange_n(&started, 1, __ATOMIC_ACQ_REL)) return;
    if (!CreateThread(0, 0, toggle_thread, 0, 0, 0))
        log_line("aspect fix: F9 toggle thread failed to start");
}

// [this+0x104] is the display aspect ratio. The engine already called tanf()
// on the horizontal FOV, so xmm0 is the value that must be scaled.
// 9/16 converts the aspect to the 16:9 reference the projection expects.
// Skip cameras whose aspect is not the window's; those are shadow, light,
// UI, or reflection cameras with their own projection.
static void scale_projection(safetyhook::Context& ctx) {
    cinematic_frame_tick();
    if (g_cinematic_stock_aspect.load(std::memory_order_relaxed)) return;
    float aspect = *(const float*)(ctx.rsi + 0x104);
    if (!aspect_matches_screen(aspect, screen_aspect())) return;
    ctx.xmm0.f32[0] = aspect_reference_tan(ctx.xmm0.f32[0], aspect);
}

// The border site is a conditional jump that must always be taken.
static void force_border_jump(safetyhook::Context& ctx) {
    if (g_cinematic_stock_aspect.load(std::memory_order_relaxed)) return;
    ctx.rflags |= 0x40;
}

// The engine's game camera loads its FOV and aspect from [rsi+0xbc] and
// [rsi+0xc0] and hands them to the camera update. RT shadows and the denoiser
// read that camera; move a 16:9 game camera to the window aspect so it
// matches the render camera the player sees.
static void bridge_game_camera(safetyhook::Context& ctx) {
    if (g_cinematic_stock_aspect.load(std::memory_order_relaxed)) return;
    float aspect = ctx.xmm2.f32[0];
    float screen = screen_aspect();
    if (!game_camera_needs_screen_aspect(aspect, screen)) return;
    ctx.xmm2.f32[0] = screen;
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

// The game camera loads FOV and aspect, then calls the camera update. The
// hook at +16 runs after both loads and before the call.
static const char game_camera_pattern[] =
    "c5 fa 10 8e bc 00 00 00 c5 fa 10 96 c0 00 00 00 c5 fa 11 7c 24 20 48 89 d9 c5 f8 28 de e8";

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
    delete g_game_camera_hook; g_game_camera_hook = 0;
}

// One line per hook: its installed RVA, or why it did not install. Each line is
// its own write_log call: write_log cuts anything over LOG_LINE_MAX, so a block
// of lines would lose the tail.
static void log_hook_line(const char* name, unsigned int matches,
                          const unsigned char* site, int installed) {
    char line[96]; char* out = line;
    out = append_str(out, name);
    out = append_str(out, " hook");
    if (matches == 1) {
        out = append_str(out, installed ? " installed at " : ": pattern found at ");
        out = append_hex(out, (ULONGLONG)(site - (const unsigned char*)game_image_base()));
    } else if (matches == 0) {
        out = append_str(out, " has failed to install: pattern not found");
    } else {
        out = append_str(out, " has failed to install: pattern matched ");
        out = append_dec(out, matches);
        out = append_str(out, " times, expected 1");
    }
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

// The caller names the failing stage, since all four sites look the same by the
// time a hook cannot be created or enabled.
static void log_aspect_result(const char* header, unsigned int pm, unsigned int sm,
                              unsigned int bm, unsigned int gm, int installed,
                              const unsigned char* projection,
                              const unsigned char* scale, const unsigned char* border,
                              const unsigned char* game_camera) {
    log_line(header);
    log_hook_line("projection", pm, projection, installed);
    log_hook_line("scale", sm, scale, installed);
    log_hook_line("border", bm, border, installed);
    log_hook_line("game camera", gm, game_camera, installed);
}

static int install_aspect_hooks(void) {
    unsigned int pm = 0, sm = 0, bm = 0, gm = 0;
    unsigned char* projection = find_site(projection_pattern, &pm);
    unsigned char* scale = find_site(scale_pattern, &sm);
    unsigned char* border_match = find_site(border_pattern, &bm);
    unsigned char* game_camera_match = find_site(game_camera_pattern, &gm);
    // Only adjust a site that matched; null + offset is non-null and would
    // read as an installed site in the log.
    unsigned char* border = border_match ? border_match + 4 : 0;
    unsigned char* game_camera = game_camera_match ? game_camera_match + 16 : 0;
    if (pm != 1 || sm != 1 || bm != 1 || gm != 1) {
        log_aspect_result("aspect ratio fix: NOT installed", pm, sm, bm, gm, 0,
                          projection, scale, border, game_camera);
        return 0;
    }
    g_projection_hook = make_hook(projection, scale_projection);
    g_scale_hook = make_hook(scale, scale_projection);
    g_border_hook = make_hook(border, force_border_jump);
    g_game_camera_hook = make_hook(game_camera, bridge_game_camera);
    if (!g_projection_hook || !g_scale_hook || !g_border_hook || !g_game_camera_hook) {
        destroy_hooks();
        log_aspect_result("aspect ratio fix: NOT installed: hook creation failed", pm, sm, bm, gm, 0,
                          projection, scale, border, game_camera);
        return 0;
    }
    // Create all hooks disabled, then enable together so a failure cannot
    // leave the projection and scale fixes out of sync.
    if (!enable_hook(g_projection_hook) || !enable_hook(g_scale_hook) ||
        !enable_hook(g_border_hook) || !enable_hook(g_game_camera_hook)) {
        destroy_hooks();
        log_aspect_result("aspect ratio fix: NOT installed: hook enable failed", pm, sm, bm, gm, 0,
                          projection, scale, border, game_camera);
        return 0;
    }
    log_aspect_result("aspect ratio fix: installed ok", pm, sm, bm, gm, 1,
                      projection, scale, border, game_camera);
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
