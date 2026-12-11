// Movie-playback hooks.
//
// The UI movie nodes (UI:WebmMovie, UI:WebmMovieAtFrame, the HDR variants, and
// the fullscreen sequence-player graphs) each resolve a movie path and call one
// shared webm lookup wrapper just before playback. Every call site has the
// same shape:
//
//     mov rcx,<movie path>
//     mov rdx,<out>
//     vzeroupper          ; <- hook, rcx is the path
//     call <shared wrapper>
//
// The wrapper itself lives in .srdata and is not plaintext when the hooks
// install, so the four .data1 call sites are hooked instead. That is the only
// place the played video's identity is visible: webm pages are stored raw in
// the SDF archive, so the zstd hook never sees them.
//
#include "movie_hook.h"
#include "cinematic_watch.h"
#include "main.h"
#include "utils.h"
#include "Hooking.Patterns.h"
#include <safetyhook.hpp>

static volatile long g_movie_installing;
static int g_movie_installed;
static int g_movie_attempts;
static volatile long g_movie_calls;

// lea <out>,...; mov rcx,<path>; mov rdx,<out>; vzeroupper; call <wrapper>
static const char movie_site0[] =
    "4c 8d 7c 24 20 48 89 c1 4c 89 fa c5 f8 77 e8 ? ? ? ? 48 89 c3 48 8b 44 24 58";
static const char movie_site1[] =
    "4c 8d 74 24 20 48 89 d9 4c 89 f2 c5 f8 77 e8 ? ? ? ? 48 89 c3 48 8b 44 24 58";
static const char movie_site2[] =
    "48 8d 5c 24 20 48 89 f9 48 89 da c5 f8 77 e8 ? ? ? ? 48 89 c7 48 8b 44 24 58";
static const char movie_site3[] =
    "4c 8d 74 24 20 4c 89 f2 c5 f8 77 e8 ? ? ? ? 48 89 c7 48 8b 44 24 58";

struct MovieSite {
    const char* pattern;
    unsigned int offset;   // hook offset inside the pattern
};

static const MovieSite k_movie_sites[] = {
    { movie_site0, 11 },
    { movie_site1, 11 },
    { movie_site2, 11 },
    { movie_site3, 8 },
};

#define MOVIE_SITE_COUNT ((int)(sizeof(k_movie_sites) / sizeof(k_movie_sites[0])))
static safetyhook::MidHook* g_movie_hooks[MOVIE_SITE_COUNT];

// The path is NUL-terminated. Bound the read so a long or corrupted string
// cannot stall the update thread.
static void watch_movie_path(safetyhook::Context& ctx) {
    const char* source = (const char*)ctx.rcx;
    if (!source) return;
    if (__atomic_fetch_add(&g_movie_calls, 1, __ATOMIC_RELAXED) == 0) {
        char line[112]; char* out = line;
        out = append_str(out, "movie hook: first call bytes=");
        for (int i = 0; i < 16; i++) {
            // Do not step into the first byte of the next page: a short string
            // ending at a page boundary would fault.
            if (i != 0 && ((ULONGLONG)(source + i) & 0xFFF) == 0) break;
            unsigned char c = (unsigned char)source[i];
            out = append_hex(out, c);
            *out++ = ' ';
            if (!c) break;  // stop after the terminator
        }
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
    char path[161];
    for (unsigned int i = 0; i < 160; i++) {
        char c = source[i];
        if (!c) { path[i] = 0; note_movie_path(path); return; }
        if ((unsigned char)c < 0x20) return;  // not a path
        path[i] = c;
    }
    path[160] = 0;
    note_movie_path(path);
}

static void log_movie_hook_result(int index, unsigned int matches,
                                  const unsigned char* site, int installed) {
    char line[128]; char* out = line;
    out = append_str(out, "movie hook [");
    out = append_dec(out, (ULONGLONG)index);
    if (matches == 1) {
        out = append_str(out, installed ? "] installed at " : "]: pattern found but hook failed at ");
        out = append_hex(out, (ULONGLONG)(site - (const unsigned char*)game_image_base()));
    } else if (matches == 0) {
        out = append_str(out, "] has failed to install: pattern not found");
    } else {
        out = append_str(out, "] has failed to install: pattern matched ");
        out = append_dec(out, matches);
        out = append_str(out, " times, expected 1");
    }
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

static int install_movie_site(int index) {
    hook::pattern match(game_image_base(), k_movie_sites[index].pattern);
    unsigned int count = (unsigned int)match.size();
    unsigned char* site = count == 1
        ? match.get(0).get<unsigned char>() + k_movie_sites[index].offset : 0;
    if (count != 1) {
        log_movie_hook_result(index, count, site, 0);
        return 0;
    }
    auto hook = safetyhook::MidHook::create((void*)site, watch_movie_path,
                                            safetyhook::MidHook::StartDisabled);
    if (!hook) {
        log_movie_hook_result(index, count, site, 0);
        return 0;
    }
    g_movie_hooks[index] = new safetyhook::MidHook(std::move(*hook));
    if (!g_movie_hooks[index]->enable()) {
        delete g_movie_hooks[index]; g_movie_hooks[index] = 0;
        log_movie_hook_result(index, count, site, 0);
        return 0;
    }
    log_movie_hook_result(index, count, site, 1);
    return 1;
}

void ensure_movie_hook(void) {
    if (__atomic_load_n(&g_movie_installed, __ATOMIC_ACQUIRE)) return;
    if (!game_image_base()) return;
    if (__atomic_exchange_n(&g_movie_installing, 1, __ATOMIC_ACQUIRE)) return;
    if (!g_movie_installed && g_movie_attempts < 2) {
        g_movie_attempts++;
        for (int i = 0; i < MOVIE_SITE_COUNT; i++) {
            if (!g_movie_hooks[i]) install_movie_site(i);
        }
        int total = 0;
        for (int i = 0; i < MOVIE_SITE_COUNT; i++) {
            if (g_movie_hooks[i]) total++;
        }
        // Retry a partial install once; a pattern that never matches stays
        // logged as failed while the others remain active.
        if (total == MOVIE_SITE_COUNT) __atomic_store_n(&g_movie_installed, 1, __ATOMIC_RELEASE);
    }
    __atomic_store_n(&g_movie_installing, 0, __ATOMIC_RELEASE);
}
