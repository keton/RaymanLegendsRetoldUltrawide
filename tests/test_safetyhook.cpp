// Proves the amalgamated SafetyHook build can modify xmm registers and flags
// at a mid-function site, which is what the aspect hooks rely on, and checks
// the aspect scaling those hooks apply.
#include <safetyhook.hpp>
#include <windows.h>
#include <string.h>
#include "../src/aspect_ratio_fix.h"

static void double_xmm0(safetyhook::Context& ctx) {
    ctx.xmm0.f32[0] *= 2.0f;
}

static void set_zero_flag(safetyhook::Context& ctx) {
    ctx.rflags |= 0x40;
}

int main(void) {
    // float g(float a, float b) { return a * b; }  (vmulss xmm0,xmm0,xmm1; ret)
    static const unsigned char multiply_code[] = {0xc5, 0xfa, 0x59, 0xc1, 0xc3};
    // int f(int x) { return x ? 2 : 1; }  with the je at +3.
    static const unsigned char branch_code[] = {
        0x83, 0xf9, 0x00,             // cmp ecx, 0
        0x74, 0x07,                   // je +7
        0xb8, 0x02, 0x00, 0x00, 0x00, // mov eax, 2
        0xc3,                         // ret
        0x90,                         // nop
        0xb8, 0x01, 0x00, 0x00, 0x00, // mov eax, 1
        0xc3,                         // ret
    };

    unsigned char* multiply = (unsigned char*)VirtualAlloc(0, 0x1000, 0x3000, PAGE_EXECUTE_READWRITE);
    unsigned char* branch = (unsigned char*)VirtualAlloc(0, 0x1000, 0x3000, PAGE_EXECUTE_READWRITE);
    if (!multiply || !branch) return 2;
    memcpy(multiply, multiply_code, sizeof(multiply_code));
    memcpy(branch, branch_code, sizeof(branch_code));
    FlushInstructionCache(GetCurrentProcess(), multiply, sizeof(multiply_code));
    FlushInstructionCache(GetCurrentProcess(), branch, sizeof(branch_code));

    float (*multiply_fn)(float, float) = (float (*)(float, float))(void*)multiply;
    int (*branch_fn)(int) = (int (*)(int))(void*)branch;
    if (multiply_fn(3.0f, 4.0f) != 12.0f) return 3;
    if (branch_fn(1) != 2) return 4;

    auto multiply_hook = safetyhook::MidHook::create((void*)multiply, double_xmm0);
    auto branch_hook = safetyhook::MidHook::create((void*)(branch + 3), set_zero_flag);
    if (!multiply_hook || !branch_hook) return 5;

    if (multiply_fn(3.0f, 4.0f) != 24.0f) return 6;
    if (branch_fn(1) != 1) return 7;

    // 16:9 is the reference (no-op); 32:9 must double the tan() value.
    if (aspect_reference_tan(1.0f, 16.0f / 9.0f) != 1.0f) return 8;
    if (aspect_reference_tan(1.0f, 32.0f / 9.0f) != 2.0f) return 9;

    // Only the render camera follows the window. A square shadow/light camera
    // must not be widened; unguarded it would be scaled by 9/16.
    if (!aspect_matches_screen(32.0f / 9.0f, 32.0f / 9.0f)) return 10;
    if (aspect_matches_screen(1.0f, 32.0f / 9.0f)) return 11;
    if (aspect_matches_screen(16.0f / 9.0f, 0.0f)) return 12;
    if (aspect_reference_tan(1.0f, 1.0f) != 9.0f / 16.0f) return 13;

    // The engine game camera is bridged only while it still says 16:9 and the
    // window is wider than 16:9.
    if (!game_camera_needs_screen_aspect(16.0f / 9.0f, 32.0f / 9.0f)) return 14;
    if (game_camera_needs_screen_aspect(32.0f / 9.0f, 32.0f / 9.0f)) return 15;
    if (game_camera_needs_screen_aspect(16.0f / 9.0f, 16.0f / 9.0f)) return 16;
    if (game_camera_needs_screen_aspect(16.0f / 9.0f, 4.0f / 3.0f)) return 17;
    return 0;
}
