// Rayman Legends Retold Ultrawide Fix: dinput8.dll proxy.
//
// Two builds:
//   -DDEBUG_BUILD=0  release: baked rules, no page dumps, short log.
//   -DDEBUG_BUILD=1  debug:   rules from .\rules next to the DLL, page dumps.
//
// The patch runs at the engine's zstd decompressor, after it writes the
// decompressed page and before the loader consumes it.
typedef unsigned long DWORD;
typedef unsigned long long QWORD;
typedef unsigned short WCHAR;
typedef void* HANDLE;
typedef void* HMODULE;
typedef void* HINSTANCE;
typedef void* LPVOID;
typedef int BOOL;
typedef long HRESULT;

#define INVALID_HANDLE_VALUE ((HANDLE)(QWORD)-1)
#define GENERIC_WRITE 0x40000000u
#define GENERIC_READ 0x80000000u
#define OPEN_EXISTING 3u
#define FILE_SHARE_READ 1u
#define FILE_SHARE_WRITE 2u
#define CREATE_NEW 1u
#define CREATE_ALWAYS 2u
#define FILE_ATTRIBUTE_NORMAL 0x80u
#define PAGE_READWRITE 4u
#define PAGE_EXECUTE_READWRITE 0x40u
#define DLL_PROCESS_ATTACH 1u

#ifndef DEBUG_BUILD
#define DEBUG_BUILD 0
#endif
#ifndef APP_VERSION
#define APP_VERSION "1.0"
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

__declspec(dllimport) HMODULE __stdcall GetModuleHandleW(const WCHAR*);
__declspec(dllimport) DWORD __stdcall GetModuleFileNameW(HMODULE, WCHAR*, DWORD);
__declspec(dllimport) HMODULE __stdcall LoadLibraryW(const WCHAR*);
__declspec(dllimport) void* __stdcall GetProcAddress(HMODULE, const char*);
__declspec(dllimport) DWORD __stdcall GetSystemDirectoryW(WCHAR*, DWORD);
__declspec(dllimport) HANDLE __stdcall CreateFileW(const WCHAR*, DWORD, DWORD, void*, DWORD, DWORD, HANDLE);
__declspec(dllimport) BOOL __stdcall CreateDirectoryW(const WCHAR*, void*);
__declspec(dllimport) BOOL __stdcall ReadFile(HANDLE, void*, DWORD, DWORD*, void*);
__declspec(dllimport) BOOL __stdcall WriteFile(HANDLE, const void*, DWORD, DWORD*, void*);
__declspec(dllimport) BOOL __stdcall CloseHandle(HANDLE);
__declspec(dllimport) BOOL __stdcall VirtualProtect(void*, QWORD, DWORD, DWORD*);
__declspec(dllimport) void* __stdcall VirtualAlloc(void*, QWORD, DWORD, DWORD);
__declspec(dllimport) HANDLE __stdcall GetCurrentProcess(void);
__declspec(dllimport) BOOL __stdcall FlushInstructionCache(HANDLE, const void*, QWORD);
__declspec(dllimport) HANDLE __stdcall FindFirstFileW(const WCHAR*, void*);
__declspec(dllimport) BOOL __stdcall FindNextFileW(HANDLE, void*);
__declspec(dllimport) BOOL __stdcall FindClose(HANDLE);

#if !DEBUG_BUILD
#include "rules_baked.h"
#endif
#include "exe_aspect_patches.h"

static char* g_game;
static HANDLE g_log;
static HMODULE g_self;
static volatile long g_lock;
static int g_zstd_hooked;
static void* g_zstd_tramp;
static int g_exe_patch_ok;
static int g_exe_patch_tries;
static volatile long g_exe_lock;

static char* pstr(char* p, const char* s) { while (*s) *p++ = *s++; return p; }
static char* phex(char* p, QWORD v) {
    char t[17]; int i = 0;
    if (!v) { *p++ = '0'; return p; }
    while (v) { unsigned d = (unsigned)(v & 15); t[i++] = (char)(d < 10 ? '0' + d : 'a' + d - 10); v >>= 4; }
    while (i) *p++ = t[--i];
    return p;
}
static char* pdec(char* p, QWORD v) {
    char t[24]; int i = 0;
    if (!v) { *p++ = '0'; return p; }
    while (v) { t[i++] = (char)('0' + (v % 10)); v /= 10; }
    while (i) *p++ = t[--i];
    return p;
}
static unsigned int str_len(const char* s) { unsigned int n = 0; while (s[n]) n++; return n; }
static int icontains(const char* s, const char* n) {
    for (; s && *s; s++) {
        const char* q = n; const char* p = s;
        while (*q && *p) {
            char a = *p, b = *q;
            if (a >= 'A' && a <= 'Z') a = (char)(a + 32);
            if (b >= 'A' && b <= 'Z') b = (char)(b + 32);
            if (a != b) break;
            p++; q++;
        }
        if (!*q) return 1;
    }
    return 0;
}
static int wicontains(const WCHAR* s, const char* n) {
    char tmp[320]; int i = 0;
    while (s && *s && i < 310) { WCHAR c = *s++; tmp[i++] = (c < 128) ? (char)c : '?'; }
    tmp[i] = 0;
    return icontains(tmp, n);
}
static int is_target(void) {
    WCHAR path[300]; DWORD n = GetModuleFileNameW((HMODULE)0, path, 300);
    if (!n || n >= 299) return 0;
    return wicontains(path, "RaymanLegendsRetold");
}

static void log_write(const char* line, DWORD len) {
    DWORD w;
    while (__atomic_exchange_n(&g_lock, 1, __ATOMIC_ACQUIRE)) { }
    if (g_log) WriteFile(g_log, line, len, &w, 0);
    __atomic_store_n(&g_lock, 0, __ATOMIC_RELEASE);
}
static void log_text(const char* text) {
    char line[256]; char* q = line;
    q = pstr(q, text);
    *q++ = '\r'; *q++ = '\n';
    log_write(line, (DWORD)(q - line));
}

static unsigned long long fnv1a64(const void* data, unsigned int n) {
    const unsigned char* p = (const unsigned char*)data;
    unsigned long long h = 0xcbf29ce484222325ULL;
    for (unsigned int i = 0; i < n; i++) { h ^= p[i]; h *= 0x100000001b3ULL; }
    return h;
}
static void mem_copy(void* dst, const void* src, unsigned int n) {
    unsigned char* d = (unsigned char*)dst;
    const unsigned char* s = (const unsigned char*)src;
    for (unsigned int i = 0; i < n; i++) d[i] = s[i];
}
static int mem_eq(const void* a, const void* b, unsigned int n) {
    const unsigned char* x = (const unsigned char*)a;
    const unsigned char* y = (const unsigned char*)b;
    for (unsigned int i = 0; i < n; i++) if (x[i] != y[i]) return 0;
    return 1;
}
static unsigned char* mem_find(const unsigned char* p, unsigned int n, const unsigned char* s, unsigned int m) {
    if (!m || n < m) return 0;
    for (unsigned int i = 0; i + m <= n; i++) {
        unsigned int j = 0;
        while (j < m && p[i + j] == s[j]) j++;
        if (j == m) return (unsigned char*)(p + i);
    }
    return 0;
}

#define MAX_RULES 64
typedef struct {
    const unsigned char* find;
    const unsigned char* repl;
    unsigned int n;
    char name[48];
} Rule;
static Rule g_rules[MAX_RULES];
static int g_rule_count;
static int g_rules_loaded;
static unsigned char g_rule_matched[MAX_RULES];
static int g_matched_total;

#if DEBUG_BUILD
static int g_dump_json, g_dump_bin, g_dump_patched;

typedef struct {
    DWORD dwFileAttributes;
    DWORD ftCreation[2], ftAccess[2], ftWrite[2];
    DWORD nFileSizeHigh, nFileSizeLow, dwReserved0, dwReserved1;
    WCHAR cFileName[260];
    WCHAR cAlternateFileName[14];
} WIN32_FIND_DATAW;

static int b64v(char c) {
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == '+') return 62;
    if (c == '/') return 63;
    return -1;
}
static int b64_decode(const char* s, unsigned char* out, unsigned int cap) {
    unsigned int acc = 0, o = 0;
    int bits = 0;
    for (; *s; s++) {
        char c = *s;
        if (c == '=') break;
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n') continue;
        int v = b64v(c);
        if (v < 0) return -1;
        acc = (acc << 6) | (unsigned int)v;
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            if (o >= cap) return -1;
            out[o++] = (unsigned char)((acc >> bits) & 0xff);
        }
        if (bits) acc &= (1u << bits) - 1;
    }
    return (int)o;
}
static int starts(const char* s, const char* p) {
    while (*p) { if (*s++ != *p++) return 0; }
    return 1;
}
static int read_rule(const WCHAR* path, const char* name) {
    HANDLE f = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, 0);
    if (!f || f == INVALID_HANDLE_VALUE) return 0;
    static char buf[65536];
    DWORD got = 0;
    BOOL ok = ReadFile(f, buf, sizeof(buf) - 1, &got, 0);
    CloseHandle(f);
    if (!ok || !got) return 0;
    buf[got] = 0;
    unsigned char find[1024], repl[1024];
    unsigned int fn = 0, rn = 0;
    char* line = buf;
    while (*line) {
        char* p = line;
        while (*p && *p != '\n') p++;
        if (*p == '\n') *p++ = 0;
        unsigned int ll = str_len(line);
        while (ll && (line[ll - 1] == '\r' || line[ll - 1] == ' ' || line[ll - 1] == '\t')) line[--ll] = 0;
        if (line[0] && line[0] != '#') {
            if (starts(line, "find=")) fn = (unsigned int)b64_decode(line + 5, find, sizeof(find));
            else if (starts(line, "replace=")) rn = (unsigned int)b64_decode(line + 8, repl, sizeof(repl));
        }
        line = p;
    }
    if (!fn || !rn || fn != rn || fn > 0x100000 || g_rule_count >= MAX_RULES) return 0;
    unsigned char* f2 = (unsigned char*)VirtualAlloc(0, fn, 0x3000, PAGE_READWRITE);
    unsigned char* r2 = (unsigned char*)VirtualAlloc(0, rn, 0x3000, PAGE_READWRITE);
    if (!f2 || !r2) return 0;
    mem_copy(f2, find, fn);
    mem_copy(r2, repl, rn);
    Rule* r = &g_rules[g_rule_count];
    r->find = f2;
    r->repl = r2;
    r->n = fn;
    int j = 0;
    for (; name[j] && j < 47; j++) r->name[j] = name[j];
    r->name[j] = 0;
    g_rule_count++;
    return 1;
}
#endif

static void log_rules(const char* source) {
    char line[160]; char* q = line;
    q = pstr(q, "rules: "); q = pdec(q, g_rule_count); *q++ = ' ';
    q = pstr(q, source);
    *q++ = '\r'; *q++ = '\n';
    log_write(line, (DWORD)(q - line));
    for (int i = 0; i < g_rule_count; i++) {
        q = line;
        q = pstr(q, "  ["); q = pdec(q, i); q = pstr(q, "] ");
        q = pstr(q, g_rules[i].name);
        *q++ = '\r'; *q++ = '\n';
        log_write(line, (DWORD)(q - line));
    }
}

static void load_rules(void) {
    if (g_rules_loaded) return;
    g_rules_loaded = 1;
#if DEBUG_BUILD
    WCHAR path[300];
    DWORD n = GetModuleFileNameW(g_self, path, 300);
    if (!n || n >= 250) { log_rules("folder (dll path)"); return; }
    WCHAR* dir = path + n;
    while (dir > path && dir[-1] != '/' && dir[-1] != (WCHAR)0x5c) dir--;
    WCHAR* q = dir;
    const char* sub = "rules\\*.rule";
    for (int i = 0; sub[i]; i++) *q++ = (WCHAR)sub[i];
    *q = 0;
    WIN32_FIND_DATAW fd;
    HANDLE h = FindFirstFileW(path, &fd);
    if (!h || h == INVALID_HANDLE_VALUE) { log_rules("folder (missing)"); return; }
    do {
        if (fd.cFileName[0] == '.') continue;
        WCHAR file[300]; WCHAR* p = file;
        for (WCHAR* s = path; s < dir; s++) *p++ = *s;
        const char* base = "rules\\";
        for (int i = 0; base[i]; i++) *p++ = (WCHAR)base[i];
        for (int i = 0; fd.cFileName[i] && i < 200; i++) *p++ = fd.cFileName[i];
        *p = 0;
        char name[48]; int j = 0;
        for (int i = 0; fd.cFileName[i] && fd.cFileName[i] != '.' && j < 47; i++) name[j++] = (char)fd.cFileName[i];
        name[j] = 0;
        read_rule(file, name);
    } while (FindNextFileW(h, &fd));
    FindClose(h);
    log_rules("folder");
#else
    g_rule_count = BAKED_RULE_COUNT;
    for (int i = 0; i < g_rule_count; i++) {
        g_rules[i].find = g_baked_rules[i].find;
        g_rules[i].repl = g_baked_rules[i].repl;
        g_rules[i].n = g_baked_rules[i].n;
        int j = 0;
        for (; g_baked_rules[i].name[j] && j < 47; j++) g_rules[i].name[j] = g_baked_rules[i].name[j];
        g_rules[i].name[j] = 0;
    }
    log_rules("baked");
#endif
}

#if DEBUG_BUILD
static int has_text(const unsigned char* p, unsigned int n, const char* s) {
    unsigned int m = str_len(s);
    if (!m || n < m) return 0;
    for (unsigned int i = 0; i + m <= n; i++) {
        unsigned int j = 0;
        while (j < m && p[i + j] == (unsigned char)s[j]) j++;
        if (j == m) return 1;
    }
    return 0;
}
static int looks_json(const unsigned char* p, unsigned int n) {
    unsigned int i = 0;
    if (n >= 3 && p[0] == 0xef && p[1] == 0xbb && p[2] == 0xbf) i = 3;
    while (i < n && (p[i] == ' ' || p[i] == '\r' || p[i] == '\n' || p[i] == '\t')) i++;
    if (i < n && (p[i] == '{' || p[i] == '[')) return 1;
    return has_text(p, n, "\"FileHeader\"") || has_text(p, n, "\"Object\"");
}
static int dump_page_dir(const char* sub, const unsigned char* page, unsigned int n, const char* ext) {
    WCHAR path[300];
    DWORD len = GetModuleFileNameW(g_self, path, 300);
    if (!len || len >= 250) return 0;
    WCHAR* dir = path + len;
    while (dir > path && dir[-1] != '/' && dir[-1] != (WCHAR)0x5c) dir--;
    WCHAR* q = dir;
    const char* root = "dumps";
    for (int i = 0; root[i]; i++) *q++ = (WCHAR)root[i];
    *q = 0;
    CreateDirectoryW(path, 0);
    q = dir;
    for (int i = 0; sub[i]; i++) *q++ = (WCHAR)sub[i];
    *q = 0;
    CreateDirectoryW(path, 0);
    unsigned long long h = fnv1a64(page, n);
    char base[80]; char* b = base;
    b = pstr(b, "page_"); b = pdec(b, n); b = pstr(b, "_"); b = phex(b, h);
    *b++ = '.'; b = pstr(b, ext); *b = 0;
    q = dir;
    for (int i = 0; sub[i]; i++) *q++ = (WCHAR)sub[i];
    for (int i = 0; base[i]; i++) *q++ = (WCHAR)base[i];
    *q = 0;
    HANDLE f = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, 0);
    if (!f || f == INVALID_HANDLE_VALUE) return 0;
    DWORD w = 0;
    WriteFile(f, page, n, &w, 0);
    CloseHandle(f);
    return 1;
}
static void dump_debug_page(const unsigned char* page, unsigned int n) {
    unsigned long long h = fnv1a64(page, n);
    if (n >= 20 && page[0] == 'S' && page[1] == 'D' && page[2] == 'P' && page[3] == 'X') {
        unsigned int jn = *(const unsigned int*)(page + 12);
        unsigned int tn = *(const unsigned int*)(page + 16);
        char line[160]; char* q = line;
        q = pstr(q, "SDPX page="); q = pdec(q, n);
        q = pstr(q, " json="); q = pdec(q, jn);
        q = pstr(q, " tail="); q = pdec(q, tn);
        q = pstr(q, " hash="); q = phex(q, h);
        *q++ = '\r'; *q++ = '\n';
        log_write(line, (DWORD)(q - line));
    }
    int json = looks_json(page, n);
    if (!json && !has_text(page, n, "PHS_HUD") && !has_text(page, n, "SequencePrompt") && !has_text(page, n, "OnboardingPrompt")) return;
    if (dump_page_dir(json ? "dumps\\json\\" : "dumps\\bin\\", page, n, json ? "json" : "bin")) {
        if (json) g_dump_json++; else g_dump_bin++;
    }
}
static void dump_patched_page(const unsigned char* page, unsigned int n) {
    if (dump_page_dir("dumps\\patched\\", page, n, "bin")) g_dump_patched++;
}
#endif

static void apply_rules(unsigned char* page, unsigned int n) {
    load_rules();
    if (!g_rule_count) return;
    unsigned long long h = fnv1a64(page, n);
    unsigned int total = 0;
    for (int i = 0; i < g_rule_count; i++) {
        Rule* r = &g_rules[i];
        unsigned int hits = 0, first = 0;
        unsigned char* p = page;
        unsigned int left = n;
        for (;;) {
            unsigned char* hit = mem_find(p, left, r->find, r->n);
            if (!hit) break;
            if (!hits) first = (unsigned int)(hit - page);
            mem_copy(hit, r->repl, r->n);
            hits++;
            p = hit + r->n;
            left = n - (unsigned int)(p - page);
        }
        if (!hits) continue;
        total += hits;
#if DEBUG_BUILD
        char line[224]; char* q = line;
        q = pstr(q, "PATCH page="); q = phex(q, h);
        q = pstr(q, " rule="); q = pdec(q, i);
        q = pstr(q, " hits="); q = pdec(q, hits);
        q = pstr(q, " off="); q = pdec(q, first);
        q = pstr(q, " name="); q = pstr(q, r->name);
        *q++ = '\r'; *q++ = '\n';
        log_write(line, (DWORD)(q - line));
#endif
        if (!g_rule_matched[i]) {
            g_rule_matched[i] = 1;
            g_matched_total++;
#if !DEBUG_BUILD
            char line[192]; char* q = line;
            q = pstr(q, "match: ["); q = pdec(q, i); q = pstr(q, "] ");
            q = pstr(q, r->name);
            q = pstr(q, " page="); q = phex(q, h);
            q = pstr(q, " hits="); q = pdec(q, hits);
            q = pstr(q, " off="); q = pdec(q, first);
            *q++ = '\r'; *q++ = '\n';
            log_write(line, (DWORD)(q - line));
#endif
        }
    }
#if DEBUG_BUILD
    if (total) dump_patched_page(page, n);
#endif
}

// The exe table in exe_aspect.json uses file offsets. Map each one through
// the mapped PE section table so a changed section layout does not silently
// point at the wrong bytes.
static unsigned int file_off_to_rva(unsigned int off) {
    unsigned char* base = (unsigned char*)g_game;
    if (!base || *(unsigned short*)base != 0x5a4d) return 0;
    unsigned int pe = *(unsigned int*)(base + 0x3c);
    if (*(unsigned int*)(base + pe) != 0x00004550u) return 0;
    unsigned short nsec = *(unsigned short*)(base + pe + 6);
    unsigned short opt = *(unsigned short*)(base + pe + 20);
    unsigned char* sec = base + pe + 24 + opt;
    for (unsigned int i = 0; i < nsec; i++, sec += 40) {
        unsigned int rawsize = *(unsigned int*)(sec + 16);
        unsigned int rawptr = *(unsigned int*)(sec + 20);
        unsigned int vaddr = *(unsigned int*)(sec + 12);
        if (off >= rawptr && off < rawptr + rawsize)
            return vaddr + (off - rawptr);
    }
    return 0;
}

#if DEBUG_BUILD
static void log_exe_sites(unsigned int* rvas) {
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* p = &g_exe_aspect_patches[i];
        char line[160]; char* q = line;
        q = pstr(q, "exe site "); q = pstr(q, p->name);
        q = pstr(q, " off="); q = phex(q, p->file_offset);
        q = pstr(q, " rva="); q = phex(q, rvas[i]);
        if (!rvas[i]) q = pstr(q, " map-fail");
        else {
            unsigned char* va = (unsigned char*)g_game + rvas[i];
            if (mem_eq(va, p->after, p->n)) q = pstr(q, " after");
            else if (mem_eq(va, p->before, p->n)) q = pstr(q, " before");
            else q = pstr(q, " unknown");
        }
        *q++ = '\r'; *q++ = '\n';
        log_write(line, (DWORD)(q - line));
    }
}
#endif

// Preflight every site before writing anything. States: before, after,
// unknown. Unknown means a different exe build or a partial patch; leave the
// image alone and let the original code run.
static int apply_exe_patches(void) {
    unsigned char* va[EXE_ASPECT_PATCH_COUNT];
    unsigned int rvas[EXE_ASPECT_PATCH_COUNT];
    int any_before = 0;
    int unknown = 0;
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* p = &g_exe_aspect_patches[i];
        rvas[i] = file_off_to_rva(p->file_offset);
        va[i] = rvas[i] ? (unsigned char*)g_game + rvas[i] : 0;
        if (!va[i]) { unknown = 1; continue; }
        if (mem_eq(va[i], p->after, p->n)) continue;
        if (mem_eq(va[i], p->before, p->n)) { any_before = 1; continue; }
        unknown = 1;
    }
#if DEBUG_BUILD
    log_exe_sites(rvas);
#endif
    if (unknown) {
        log_text("exe: aspect skipped (unknown build)");
        return 0;
    }
    if (!any_before) {
        log_text("exe: aspect already patched");
        return 1;
    }
    DWORD old[EXE_ASPECT_PATCH_COUNT];
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) old[i] = 0;
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* p = &g_exe_aspect_patches[i];
        if (!mem_eq(va[i], p->before, p->n)) continue;
        if (!VirtualProtect(va[i], p->n, PAGE_EXECUTE_READWRITE, &old[i])) {
            for (unsigned int j = 0; j < i; j++) {
                if (!old[j]) continue;
                DWORD o = 0;
                VirtualProtect(va[j], g_exe_aspect_patches[j].n, old[j], &o);
            }
            log_text("exe: aspect skipped (protect)");
            return 0;
        }
    }
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* p = &g_exe_aspect_patches[i];
        if (!mem_eq(va[i], p->before, p->n)) continue;
        mem_copy(va[i], p->after, p->n);
        FlushInstructionCache(GetCurrentProcess(), va[i], p->n);
    }
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        if (!old[i]) continue;
        DWORD o = 0;
        VirtualProtect(va[i], g_exe_aspect_patches[i].n, old[i], &o);
    }
    log_text("exe: aspect ok");
    return 1;
}

// DllMain runs before the exe entry. Retry once on the first zstd call in
// case a packer decrypted or copied the code after DllMain.
static void ensure_exe_patches(void) {
    if (g_exe_patch_ok || g_exe_patch_tries >= 2) return;
    while (__atomic_exchange_n(&g_exe_lock, 1, __ATOMIC_ACQUIRE)) { }
    if (!g_exe_patch_ok && g_exe_patch_tries < 2) {
        g_exe_patch_tries++;
        g_exe_patch_ok = apply_exe_patches();
    }
    __atomic_store_n(&g_exe_lock, 0, __ATOMIC_RELEASE);
}

typedef long long (__stdcall *zstd_fn_t)(void*, unsigned int, void*, unsigned int, void*, void*, void*);

static long long __stdcall HookZstd(void* src, unsigned int srcSize, void* dst, unsigned int dstSize,
                                    void* o1, void* o2, void* o3) {
    if (!g_exe_patch_ok) ensure_exe_patches();
    long long r = ((zstd_fn_t)g_zstd_tramp)(src, srcSize, dst, dstSize, o1, o2, o3);
#if DEBUG_BUILD
    if (dst && dstSize) dump_debug_page((const unsigned char*)dst, dstSize);
#endif
    if (dst && dstSize) apply_rules((unsigned char*)dst, dstSize);
    return r;
}

static int install_one(QWORD target, void* hook, int n, void** tramp) {
    unsigned char* t = (unsigned char*)target;
    if (n < 12) return 0;
    void* mem = VirtualAlloc(0, 64, 0x3000, PAGE_EXECUTE_READWRITE);
    if (!mem) return 0;
    unsigned char* p = (unsigned char*)mem;
    for (int i = 0; i < n; i++) p[i] = t[i];
    p[n] = 0x48; p[n + 1] = 0xB8;
    *(QWORD*)(p + n + 2) = (QWORD)(target + n);
    p[n + 10] = 0xFF; p[n + 11] = 0xE0;
    DWORD old = 0;
    if (!VirtualProtect(t, n, PAGE_EXECUTE_READWRITE, &old)) return 0;
    t[0] = 0x48; t[1] = 0xB8;
    *(QWORD*)(t + 2) = (QWORD)hook;
    t[10] = 0xFF; t[11] = 0xE0;
    for (int i = 12; i < n; i++) t[i] = 0x90;
    VirtualProtect(t, n, old, &old);
    FlushInstructionCache(GetCurrentProcess(), t, n);
    *tramp = mem;
    return 1;
}

static void log_hook(int ok) {
    log_text(ok ? "hook: zstd ok" : "hook: zstd SKIP (unsupported exe build)");
}

static int install_zstd_hook(void) {
    if (g_zstd_hooked) return 1;
    unsigned char* t = (unsigned char*)g_game + 0x31d380;
    static const unsigned char e[14] = {0x41,0x57,0x41,0x56,0x41,0x54,0x56,0x57,0x55,0x53,0x48,0x83,0xec,0x40};
    for (int i = 0; i < 14; i++) {
        if (t[i] != e[i]) { log_hook(0); return 0; }
    }
    if (!install_one((QWORD)t, (void*)HookZstd, 14, (void**)&g_zstd_tramp)) { log_hook(0); return 0; }
    g_zstd_hooked = 1;
    log_hook(1);
    return 1;
}

__declspec(dllexport) HRESULT __stdcall DirectInput8Create(void* a, DWORD b, const void* c, void** d, void* e) {
    typedef HRESULT (__stdcall *fn_t)(void*, DWORD, const void*, void**, void*);
    static fn_t fn;
    if (!fn) {
        WCHAR sys[300]; DWORD n = GetSystemDirectoryW(sys, 300);
        if (n && n < 280) {
            WCHAR* p = sys + n; *p++ = '\\';
            const char* dll = "dinput8.dll";
            for (int i = 0; dll[i]; i++) *p++ = (WCHAR)dll[i];
            *p = 0;
            HMODULE h = LoadLibraryW(sys);
            if (h) fn = (fn_t)GetProcAddress(h, "DirectInput8Create");
        }
    }
    if (fn) return fn(a, b, c, d, e);
    return (HRESULT)0x80004005;
}

BOOL __stdcall DllMain(HINSTANCE self, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == 0) {
        char line[128]; char* q = line;
#if DEBUG_BUILD
        q = pstr(q, "dumps: json="); q = pdec(q, g_dump_json);
        q = pstr(q, " bin="); q = pdec(q, g_dump_bin);
        q = pstr(q, " patched="); q = pdec(q, g_dump_patched);
        *q++ = '\r'; *q++ = '\n';
        log_write(line, (DWORD)(q - line));
        q = line;
#endif
        q = pstr(q, "matched "); q = pdec(q, g_matched_total);
        q = pstr(q, "/"); q = pdec(q, g_rule_count); q = pstr(q, " rules");
        *q++ = '\r'; *q++ = '\n';
        log_write(line, (DWORD)(q - line));
        return 1;
    }
    if (reason != DLL_PROCESS_ATTACH) return 1;
    g_game = (char*)GetModuleHandleW((const WCHAR*)0);
    g_self = self;
    if (!is_target()) return 1;

    WCHAR lp[300]; DWORD ln = GetModuleFileNameW(self, lp, 300);
    if (ln && ln < 280) {
        WCHAR* p = lp + ln;
        while (p > lp && p[-1] != '\\' && p[-1] != '/') p--;
        const char* fn = "dinput8_log.txt";
        for (int j = 0; fn[j]; j++) *p++ = (WCHAR)fn[j];
        *p = 0;
        g_log = CreateFileW(lp, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0);
        if (g_log == INVALID_HANDLE_VALUE) g_log = 0;
    }
    if (g_log) {
        char line[96]; char* q = line;
        q = pstr(q, g_banner);
        *q++ = '\r'; *q++ = '\n';
        log_write(line, (DWORD)(q - line));
    }
    install_zstd_hook();
    ensure_exe_patches();
    load_rules();
    return 1;
}
