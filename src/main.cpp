// Rayman Legends Retold Ultrawide Fix: dinput8.dll proxy.
//
// Two builds:
//   -DDEBUG_BUILD=0  release: no page dumps, short log.
//   -DDEBUG_BUILD=1  debug:   page dumps and detailed log.
// Both use the same baked rules.
#include <windows.h>
#include "main.h"
#include "utils.h"
#include "zstd_hook.h"
#include "aspect_ratio_fix.h"
#include "movie_hook.h"

#ifndef DEBUG_BUILD
#define DEBUG_BUILD 0
#endif
#ifndef APP_VERSION
#define APP_VERSION "0.0"
#endif
#if DEBUG_BUILD
#define BUILD_KIND "debug"
#else
#define BUILD_KIND "release"
#endif
// Keep the banner out of the mergeable string section and non-const so the
// compiler must read the array instead of folding it back into a literal.
char g_banner[] __attribute__((section(".rodata.banner"))) =
    "Rayman Legends Retold Ultrawide Fix " APP_VERSION " " BUILD_KIND;

static char* g_game_base;          // mapped exe image, set in DllMain

char* game_image_base(void) { return g_game_base; }

// True only when the loaded exe is the game, so the DLL stays inert in any
// other process that happens to load it.
static int is_game_process(void) {
    WCHAR path[300]; DWORD len = GetModuleFileNameW((HMODULE)0, path, 300);
    if (!len || len >= 299) return 0;
    return wstr_contains_ci(path, "RaymanLegendsRetold");
}

#ifdef __cplusplus
extern "C" {
#endif

// Exported proxy: load the real system dinput8.dll once and forward the call.
__declspec(dllexport) HRESULT __stdcall DirectInput8Create(void* instance, DWORD version, const void* iid, void** out, void* outer) {
    typedef HRESULT (__stdcall *direct_input_create_fn)(void*, DWORD, const void*, void**, void*);
    static direct_input_create_fn fn;
    if (!fn) {
        WCHAR system_path[300]; DWORD path_len = GetSystemDirectoryW(system_path, 300);
        if (path_len && path_len < 280) {
            WCHAR* out_path = system_path + path_len;
            *out_path++ = '\\';
            append_wide_ascii(out_path, "dinput8.dll");
            HMODULE real_dll = LoadLibraryW(system_path);
            if (real_dll) fn = (direct_input_create_fn)(void*)GetProcAddress(real_dll, "DirectInput8Create");
        }
    }
    if (fn) return fn(instance, version, iid, out, outer);
    return (HRESULT)0x80004005;
}

// Attach: open the log next to the DLL, hook zstd, install the aspect hooks,
// load rules. Detach: log the dump counters and how many rules ever matched.
BOOL __stdcall DllMain(HINSTANCE self, DWORD reason, LPVOID reserved) {
    if (reason == DLL_PROCESS_DETACH) {
        // Non-null reserved means process termination: the writer thread is
        // gone, so write the summary synchronously instead of queueing it.
        if (reserved) log_begin_process_exit();
        report_shutdown();
        log_flush(5000);
        return 1;
    }
    if (reason != DLL_PROCESS_ATTACH) return 1;
    g_game_base = (char*)GetModuleHandleW((const WCHAR*)0);
    if (!is_game_process()) { g_game_base = 0; return 1; }

    log_open_next_to_module(self);
    log_line(g_banner);
    install_zstd_hook(self);
    ensure_aspect_hooks();
    ensure_movie_hook();
    start_aspect_toggle_hotkey();
    load_rules();
    return 1;
}

#ifdef __cplusplus
}
#endif
