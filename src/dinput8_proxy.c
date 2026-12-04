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
#define MEM_RELEASE 0x8000u
#define DLL_PROCESS_DETACH 0u
#define DLL_PROCESS_ATTACH 1u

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
__declspec(dllimport) BOOL __stdcall VirtualFree(void*, QWORD, DWORD);
__declspec(dllimport) HANDLE __stdcall GetCurrentProcess(void);
__declspec(dllimport) BOOL __stdcall FlushInstructionCache(HANDLE, const void*, QWORD);
__declspec(dllimport) HANDLE __stdcall FindFirstFileW(const WCHAR*, void*);
__declspec(dllimport) BOOL __stdcall FindNextFileW(HANDLE, void*);
__declspec(dllimport) BOOL __stdcall FindClose(HANDLE);

#if !DEBUG_BUILD
#include "rules_baked.h"
#endif
#include "exe_aspect_patches.h"

static char* g_game_base;          // mapped exe image, set in DllMain
static HANDLE g_log_file;
static HMODULE g_self_module;      // this DLL
static volatile long g_log_lock;   // spinlock around WriteFile
static int g_zstd_hook_installed;
static void* g_zstd_trampoline;    // original 14 prologue bytes + jump back
static int g_exe_patched;
static int g_exe_patch_attempts;
static volatile long g_exe_patch_lock;

// Append a NUL-terminated literal to `out` and return the new end. Used
// instead of snprintf because the CRT is not linked.
static char* append_str(char* out, const char* text) { while (*text) *out++ = *text++; return out; }

// Append a 64-bit value as lowercase hex, no zero padding.
static char* append_hex(char* out, QWORD value) {
    char digits[17]; int len = 0;
    if (!value) { *out++ = '0'; return out; }
    while (value) { unsigned d = (unsigned)(value & 15); digits[len++] = (char)(d < 10 ? '0' + d : 'a' + d - 10); value >>= 4; }
    while (len) *out++ = digits[--len];
    return out;
}

// Append a 64-bit value as decimal.
static char* append_dec(char* out, QWORD value) {
    char digits[24]; int len = 0;
    if (!value) { *out++ = '0'; return out; }
    while (value) { digits[len++] = (char)('0' + (value % 10)); value /= 10; }
    while (len) *out++ = digits[--len];
    return out;
}

// Length of a NUL-terminated string; the CRT is not linked.
static unsigned int text_length(const char* text) { unsigned int len = 0; while (text[len]) len++; return len; }

// Where the file name starts in a module path, i.e. the end of its directory.
// Callers append there to turn "C:\game\foo.exe" into a sibling path.
static WCHAR* dll_dir_end(WCHAR* module_path) {
    WCHAR* end = module_path;
    while (*end) end++;
    while (end > module_path && end[-1] != '\\' && end[-1] != '/') end--;
    return end;
}

// Write an ASCII string as wide chars at `out` and terminate it; returns the
// new end so callers can chain appends.
static WCHAR* append_wide_ascii(WCHAR* out, const char* text) {
    for (int i = 0; text[i]; i++) *out++ = (WCHAR)text[i];
    *out = 0;
    return out;
}

// Case-insensitive substring test over two narrow strings.
static int str_contains_ci(const char* haystack, const char* needle) {
    for (; haystack && *haystack; haystack++) {
        const char* h = haystack;
        const char* n = needle;
        while (*n && *h) {
            char a = *h, b = *n;
            if (a >= 'A' && a <= 'Z') a = (char)(a + 32);
            if (b >= 'A' && b <= 'Z') b = (char)(b + 32);
            if (a != b) break;
            h++; n++;
        }
        if (!*n) return 1;
    }
    return 0;
}

// Narrow a wide path (non-ASCII becomes '?') and substring-test it.
static int wstr_contains_ci(const WCHAR* wide, const char* needle) {
    char narrow[320]; int len = 0;
    while (wide && *wide && len < 310) { WCHAR c = *wide++; narrow[len++] = (c < 128) ? (char)c : '?'; }
    narrow[len] = 0;
    return str_contains_ci(narrow, needle);
}

// True only when the loaded exe is the game, so the DLL stays inert in any
// other process that happens to load it.
static int is_game_process(void) {
    WCHAR path[300]; DWORD len = GetModuleFileNameW((HMODULE)0, path, 300);
    if (!len || len >= 299) return 0;
    return wstr_contains_ci(path, "RaymanLegendsRetold");
}

// Write one prebuilt buffer to the log under a spinlock, so threads do not
// interleave partial lines.
static void write_log(const char* buf, DWORD len) {
    DWORD written;
    while (__atomic_exchange_n(&g_log_lock, 1, __ATOMIC_ACQUIRE)) { }
    if (g_log_file) WriteFile(g_log_file, buf, len, &written, 0);
    __atomic_store_n(&g_log_lock, 0, __ATOMIC_RELEASE);
}

// Append a message plus CRLF as one log line.
static void log_line(const char* message) {
    char line[256]; char* out = line;
    out = append_str(out, message);
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

// FNV-1a 64-bit hash of a page, used to name dumps and correlate log lines.
static unsigned long long fnv1a64(const void* data, unsigned int len) {
    const unsigned char* p = (const unsigned char*)data;
    unsigned long long hash = 0xcbf29ce484222325ULL;
    for (unsigned int i = 0; i < len; i++) { hash ^= p[i]; hash *= 0x100000001b3ULL; }
    return hash;
}

// Copy `len` bytes (memcpy replacement; the CRT is not linked).
static void copy_bytes(void* dst, const void* src, unsigned int len) {
    unsigned char* d = (unsigned char*)dst;
    const unsigned char* s = (const unsigned char*)src;
    for (unsigned int i = 0; i < len; i++) d[i] = s[i];
}

// Compare `len` bytes (memcmp replacement).
static int bytes_equal(const void* a, const void* b, unsigned int len) {
    const unsigned char* x = (const unsigned char*)a;
    const unsigned char* y = (const unsigned char*)b;
    for (unsigned int i = 0; i < len; i++) if (x[i] != y[i]) return 0;
    return 1;
}

// First occurrence of `needle` in `haystack`, or null. Naive scan is fine:
// rules are few and pages are small.
static unsigned char* find_bytes(const unsigned char* haystack, unsigned int haystack_len,
                                 const unsigned char* needle, unsigned int needle_len) {
    if (!needle_len || haystack_len < needle_len) return 0;
    for (unsigned int i = 0; i + needle_len <= haystack_len; i++) {
        unsigned int j = 0;
        while (j < needle_len && haystack[i + j] == needle[j]) j++;
        if (j == needle_len) return (unsigned char*)(haystack + i);
    }
    return 0;
}

// One byte pattern and its same-length replacement.
#define MAX_RULES 64
typedef struct {
    const unsigned char* find;
    const unsigned char* replace;
    unsigned int size;
    char name[48];
} ByteRule;
static ByteRule g_rules[MAX_RULES];
static int g_rule_count;
static int g_rules_loaded;
static unsigned char g_rule_already_logged[MAX_RULES];  // one "match:" line per rule
static int g_rule_match_total;

#if DEBUG_BUILD
static int g_dump_json, g_dump_bin, g_dump_patched;

typedef struct {
    DWORD dwFileAttributes;
    DWORD ftCreation[2], ftAccess[2], ftWrite[2];
    DWORD nFileSizeHigh, nFileSizeLow, dwReserved0, dwReserved1;
    WCHAR cFileName[260];
    WCHAR cAlternateFileName[14];
} WIN32_FIND_DATAW;

// Value of one base64 character, or -1.
static int base64_value(char c) {
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == '+') return 62;
    if (c == '/') return 63;
    return -1;
}

// Decode base64 into `out`; returns byte count, or -1 on bad input or overflow.
static int base64_decode(const char* text, unsigned char* out, unsigned int cap) {
    unsigned int acc = 0, written = 0;
    int bits = 0;
    for (; *text; text++) {
        char c = *text;
        if (c == '=') break;
        if (c == ' ' || c == '\t' || c == '\r' || c == '\n') continue;
        int value = base64_value(c);
        if (value < 0) return -1;
        acc = (acc << 6) | (unsigned int)value;
        bits += 6;
        if (bits >= 8) {
            bits -= 8;
            if (written >= cap) return -1;
            out[written++] = (unsigned char)((acc >> bits) & 0xff);
        }
        if (bits) acc &= (1u << bits) - 1;
    }
    return (int)written;
}

// True when `text` starts with `prefix`.
static int starts_with(const char* text, const char* prefix) {
    while (*prefix) { if (*text++ != *prefix++) return 0; }
    return 1;
}

// Parse one .rule file: "find=" and "replace=" base64 lines. On success the
// decoded bytes are copied into VirtualAlloc memory and appended to g_rules.
static int read_rule_file(const WCHAR* path, const char* rule_name) {
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, 0);
    if (!file || file == INVALID_HANDLE_VALUE) return 0;
    static char file_text[65536];
    DWORD got = 0;
    BOOL ok = ReadFile(file, file_text, sizeof(file_text) - 1, &got, 0);
    CloseHandle(file);
    if (!ok || !got) return 0;
    file_text[got] = 0;
    unsigned char find_data[1024], replace_data[1024];
    unsigned int find_len = 0, replace_len = 0;
    char* line = file_text;
    while (*line) {
        char* line_end = line;
        while (*line_end && *line_end != '\n') line_end++;
        if (*line_end == '\n') *line_end++ = 0;
        unsigned int line_len = text_length(line);
        while (line_len && (line[line_len - 1] == '\r' || line[line_len - 1] == ' ' || line[line_len - 1] == '\t')) line[--line_len] = 0;
        if (line[0] && line[0] != '#') {
            if (starts_with(line, "find=")) find_len = (unsigned int)base64_decode(line + 5, find_data, sizeof(find_data));
            else if (starts_with(line, "replace=")) replace_len = (unsigned int)base64_decode(line + 8, replace_data, sizeof(replace_data));
        }
        line = line_end;
    }
    if (!find_len || !replace_len || find_len != replace_len || find_len > 0x100000 || g_rule_count >= MAX_RULES) return 0;
    unsigned char* find_copy = (unsigned char*)VirtualAlloc(0, find_len, 0x3000, PAGE_READWRITE);
    unsigned char* replace_copy = (unsigned char*)VirtualAlloc(0, replace_len, 0x3000, PAGE_READWRITE);
    if (!find_copy || !replace_copy) return 0;
    copy_bytes(find_copy, find_data, find_len);
    copy_bytes(replace_copy, replace_data, replace_len);
    ByteRule* rule = &g_rules[g_rule_count];
    rule->find = find_copy;
    rule->replace = replace_copy;
    rule->size = find_len;
    int len = 0;
    for (; rule_name[len] && len < 47; len++) rule->name[len] = rule_name[len];
    rule->name[len] = 0;
    g_rule_count++;
    return 1;
}
#endif

// Log the rule count and source, then each rule's index and name.
static void log_rule_list(const char* source) {
    char line[160]; char* out = line;
    out = append_str(out, "rules: "); out = append_dec(out, g_rule_count); *out++ = ' ';
    out = append_str(out, source);
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
    for (int i = 0; i < g_rule_count; i++) {
        out = line;
        out = append_str(out, "  ["); out = append_dec(out, i); out = append_str(out, "] ");
        out = append_str(out, g_rules[i].name);
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
}

// Fill g_rules once: debug builds scan rules\*.rule next to this DLL, release
// builds copy the baked arrays.
static void load_rules(void) {
    if (g_rules_loaded) return;
    g_rules_loaded = 1;
#if DEBUG_BUILD
    WCHAR search_path[300];
    DWORD path_len = GetModuleFileNameW(g_self_module, search_path, 300);
    if (!path_len || path_len >= 250) { log_rule_list("folder (dll path)"); return; }
    WCHAR* dir_end = dll_dir_end(search_path);
    append_wide_ascii(dir_end, "rules\\*.rule");
    WIN32_FIND_DATAW found;
    HANDLE find_handle = FindFirstFileW(search_path, &found);
    if (!find_handle || find_handle == INVALID_HANDLE_VALUE) { log_rule_list("folder (missing)"); return; }
    do {
        if (found.cFileName[0] == '.') continue;
        // 249-unit dir + "rules\" + 200-unit file name + NUL.
        WCHAR rule_path[560];
        unsigned int dir_len = (unsigned int)(dir_end - search_path);
        copy_bytes(rule_path, search_path, dir_len * sizeof(WCHAR));
        WCHAR* path_out = append_wide_ascii(rule_path + dir_len, "rules\\");
        for (int i = 0; found.cFileName[i] && i < 200; i++) *path_out++ = found.cFileName[i];
        *path_out = 0;
        char rule_name[48]; int len = 0;
        for (int i = 0; found.cFileName[i] && found.cFileName[i] != '.' && len < 47; i++) rule_name[len++] = (char)found.cFileName[i];
        rule_name[len] = 0;
        read_rule_file(rule_path, rule_name);
    } while (FindNextFileW(find_handle, &found));
    FindClose(find_handle);
    log_rule_list("folder");
#else
    g_rule_count = BAKED_RULE_COUNT;
    for (int i = 0; i < g_rule_count; i++) {
        g_rules[i].find = g_baked_rules[i].find;
        g_rules[i].replace = g_baked_rules[i].repl;
        g_rules[i].size = g_baked_rules[i].n;
        int len = 0;
        for (; g_baked_rules[i].name[len] && len < 47; len++) g_rules[i].name[len] = g_baked_rules[i].name[len];
        g_rules[i].name[len] = 0;
    }
    log_rule_list("baked");
#endif
}

#if DEBUG_BUILD
// Literal ASCII search in a page buffer, used only to decide whether a page is
// worth dumping.
static int contains_text(const unsigned char* page, unsigned int len, const char* text) {
    unsigned int text_len = text_length(text);
    if (!text_len || len < text_len) return 0;
    for (unsigned int i = 0; i + text_len <= len; i++) {
        unsigned int j = 0;
        while (j < text_len && page[i + j] == (unsigned char)text[j]) j++;
        if (j == text_len) return 1;
    }
    return 0;
}

// Guess whether a page is JSON: BOM or leading whitespace then '{'/'[', or a
// known JSON key anywhere in the page.
static int looks_like_json(const unsigned char* page, unsigned int len) {
    unsigned int i = 0;
    if (len >= 3 && page[0] == 0xef && page[1] == 0xbb && page[2] == 0xbf) i = 3;
    while (i < len && (page[i] == ' ' || page[i] == '\r' || page[i] == '\n' || page[i] == '\t')) i++;
    if (i < len && (page[i] == '{' || page[i] == '[')) return 1;
    return contains_text(page, len, "\"FileHeader\"") || contains_text(page, len, "\"Object\"");
}

// Write a page to dumps\<sub_dir>\page_<size>_<hash>.<extension> next to this
// DLL. CREATE_NEW makes repeats a harmless no-op.
static int dump_page(const char* sub_dir, const unsigned char* page, unsigned int len, const char* extension) {
    WCHAR path[300];
    DWORD path_len = GetModuleFileNameW(g_self_module, path, 300);
    if (!path_len || path_len >= 250) return 0;
    WCHAR* dir_end = dll_dir_end(path);
    append_wide_ascii(dir_end, "dumps");
    CreateDirectoryW(path, 0);
    append_wide_ascii(dir_end, sub_dir);
    CreateDirectoryW(path, 0);
    unsigned long long content_hash = fnv1a64(page, len);
    char file_name[80]; char* name_out = file_name;
    name_out = append_str(name_out, "page_"); name_out = append_dec(name_out, len);
    name_out = append_str(name_out, "_"); name_out = append_hex(name_out, content_hash);
    *name_out++ = '.'; name_out = append_str(name_out, extension); *name_out = 0;
    WCHAR* out = append_wide_ascii(dir_end, sub_dir);
    append_wide_ascii(out, file_name);
    HANDLE file = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, 0);
    if (!file || file == INVALID_HANDLE_VALUE) return 0;
    DWORD written = 0;
    WriteFile(file, page, len, &written, 0);
    CloseHandle(file);
    return 1;
}

// Debug-only: log the SDPX header of every page and dump the pages that look
// like HUD/onboarding JSON or binary.
static void dump_interesting_page(const unsigned char* page, unsigned int len) {
    unsigned long long content_hash = fnv1a64(page, len);
    if (len >= 20 && page[0] == 'S' && page[1] == 'D' && page[2] == 'P' && page[3] == 'X') {
        unsigned int json_len = *(const unsigned int*)(page + 12);
        unsigned int tail_len = *(const unsigned int*)(page + 16);
        char line[160]; char* out = line;
        out = append_str(out, "SDPX page="); out = append_dec(out, len);
        out = append_str(out, " json="); out = append_dec(out, json_len);
        out = append_str(out, " tail="); out = append_dec(out, tail_len);
        out = append_str(out, " hash="); out = append_hex(out, content_hash);
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
    int is_json = looks_like_json(page, len);
    if (!is_json && !contains_text(page, len, "PHS_HUD") && !contains_text(page, len, "SequencePrompt") && !contains_text(page, len, "OnboardingPrompt")) return;
    if (dump_page(is_json ? "dumps\\json\\" : "dumps\\bin\\", page, len, is_json ? "json" : "bin")) {
        if (is_json) g_dump_json++; else g_dump_bin++;
    }
}

// Debug-only: dump a page after at least one rule changed it.
static void dump_patched_page(const unsigned char* page, unsigned int len) {
    if (dump_page("dumps\\patched\\", page, len, "bin")) g_dump_patched++;
}
#endif

// Replace every occurrence of each rule's pattern in a decompressed page. The
// first hit per rule is logged once; debug builds log every hit and dump the
// patched page.
static void apply_rules(unsigned char* page, unsigned int len) {
    load_rules();
    if (!g_rule_count) return;
    unsigned long long page_hash = fnv1a64(page, len);
    unsigned int hits_total = 0;
    for (int i = 0; i < g_rule_count; i++) {
        ByteRule* rule = &g_rules[i];
        unsigned int hits = 0, first_offset = 0;
        unsigned char* cursor = page;
        unsigned int remaining = len;
        for (;;) {
            unsigned char* hit = find_bytes(cursor, remaining, rule->find, rule->size);
            if (!hit) break;
            if (!hits) first_offset = (unsigned int)(hit - page);
            copy_bytes(hit, rule->replace, rule->size);
            hits++;
            cursor = hit + rule->size;
            remaining = len - (unsigned int)(cursor - page);
        }
        if (!hits) continue;
        hits_total += hits;
#if DEBUG_BUILD
        char line[224]; char* out = line;
        out = append_str(out, "PATCH page="); out = append_hex(out, page_hash);
        out = append_str(out, " rule="); out = append_dec(out, i);
        out = append_str(out, " hits="); out = append_dec(out, hits);
        out = append_str(out, " off="); out = append_dec(out, first_offset);
        out = append_str(out, " name="); out = append_str(out, rule->name);
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
#endif
        if (!__atomic_exchange_n(&g_rule_already_logged[i], 1, __ATOMIC_ACQ_REL)) {
            __atomic_add_fetch(&g_rule_match_total, 1, __ATOMIC_RELAXED);
#if !DEBUG_BUILD
            char line[192]; char* out = line;
            out = append_str(out, "match: ["); out = append_dec(out, i); out = append_str(out, "] ");
            out = append_str(out, rule->name);
            out = append_str(out, " page="); out = append_hex(out, page_hash);
            out = append_str(out, " hits="); out = append_dec(out, hits);
            out = append_str(out, " off="); out = append_dec(out, first_offset);
            *out++ = '\r'; *out++ = '\n';
            write_log(line, (DWORD)(out - line));
#endif
        }
    }
#if DEBUG_BUILD
    if (hits_total) dump_patched_page(page, len);
#endif
}

// The exe table in exe_aspect.json uses file offsets. Map each one through
// the mapped PE section table so a changed section layout does not silently
// point at the wrong bytes. Returns 0 when the offset is not inside a section.
static unsigned int file_offset_to_rva(unsigned int file_offset) {
    unsigned char* image = (unsigned char*)g_game_base;
    if (!image || *(unsigned short*)image != 0x5a4d) return 0;
    unsigned int nt_offset = *(unsigned int*)(image + 0x3c);
    if (*(unsigned int*)(image + nt_offset) != 0x00004550u) return 0;
    unsigned short section_count = *(unsigned short*)(image + nt_offset + 6);
    unsigned short optional_header_size = *(unsigned short*)(image + nt_offset + 20);
    unsigned char* section = image + nt_offset + 24 + optional_header_size;
    for (unsigned int i = 0; i < section_count; i++, section += 40) {
        unsigned int raw_size = *(unsigned int*)(section + 16);
        unsigned int raw_offset = *(unsigned int*)(section + 20);
        unsigned int virtual_address = *(unsigned int*)(section + 12);
        if (file_offset >= raw_offset && file_offset < raw_offset + raw_size)
            return virtual_address + (file_offset - raw_offset);
    }
    return 0;
}

#if DEBUG_BUILD
// Debug-only: log each site's file offset, mapped RVA, and whether it already
// holds the original or patched bytes.
static void log_exe_patch_sites(unsigned int* rva_by_site) {
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* patch = &g_exe_aspect_patches[i];
        char line[160]; char* out = line;
        out = append_str(out, "exe site "); out = append_str(out, patch->name);
        out = append_str(out, " off="); out = append_hex(out, patch->file_offset);
        out = append_str(out, " rva="); out = append_hex(out, rva_by_site[i]);
        if (!rva_by_site[i]) out = append_str(out, " map-fail");
        else {
            unsigned char* site = (unsigned char*)g_game_base + rva_by_site[i];
            if (bytes_equal(site, patch->after, patch->n)) out = append_str(out, " after");
            else if (bytes_equal(site, patch->before, patch->n)) out = append_str(out, " before");
            else out = append_str(out, " unknown");
        }
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
}
#endif

// Preflight every site before writing anything. States: before, after,
// unknown. Unknown means a different exe build or a partial patch; leave the
// image alone and let the original code run.
static int apply_exe_patches(void) {
    unsigned char* site_addr[EXE_ASPECT_PATCH_COUNT];
    unsigned int rva_by_site[EXE_ASPECT_PATCH_COUNT];
    int any_original = 0;
    int unknown_build = 0;
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* patch = &g_exe_aspect_patches[i];
        rva_by_site[i] = file_offset_to_rva(patch->file_offset);
        site_addr[i] = rva_by_site[i] ? (unsigned char*)g_game_base + rva_by_site[i] : 0;
        if (!site_addr[i]) { unknown_build = 1; continue; }
        if (bytes_equal(site_addr[i], patch->after, patch->n)) continue;
        if (bytes_equal(site_addr[i], patch->before, patch->n)) { any_original = 1; continue; }
        unknown_build = 1;
    }
#if DEBUG_BUILD
    log_exe_patch_sites(rva_by_site);
#endif
    if (unknown_build) {
        log_line("exe: aspect skipped (unknown build)");
        return 0;
    }
    if (!any_original) {
        log_line("exe: aspect already patched");
        return 1;
    }
    DWORD old_protect[EXE_ASPECT_PATCH_COUNT];
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) old_protect[i] = 0;
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* patch = &g_exe_aspect_patches[i];
        if (!bytes_equal(site_addr[i], patch->before, patch->n)) continue;
        if (!VirtualProtect(site_addr[i], patch->n, PAGE_EXECUTE_READWRITE, &old_protect[i])) {
            for (unsigned int j = 0; j < i; j++) {
                if (!old_protect[j]) continue;
                DWORD restored = 0;
                VirtualProtect(site_addr[j], g_exe_aspect_patches[j].n, old_protect[j], &restored);
            }
            log_line("exe: aspect skipped (protect)");
            return 0;
        }
    }
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        const ExeAspectPatch* patch = &g_exe_aspect_patches[i];
        if (!bytes_equal(site_addr[i], patch->before, patch->n)) continue;
        copy_bytes(site_addr[i], patch->after, patch->n);
        FlushInstructionCache(GetCurrentProcess(), site_addr[i], patch->n);
    }
    for (unsigned int i = 0; i < EXE_ASPECT_PATCH_COUNT; i++) {
        if (!old_protect[i]) continue;
        DWORD restored = 0;
        VirtualProtect(site_addr[i], g_exe_aspect_patches[i].n, old_protect[i], &restored);
    }
    log_line("exe: aspect ok");
    return 1;
}

// DllMain runs before the exe entry. Retry once on the first zstd call in
// case a packer decrypted or copied the code after DllMain.
static void ensure_exe_patches(void) {
    if (g_exe_patched || g_exe_patch_attempts >= 2) return;
    while (__atomic_exchange_n(&g_exe_patch_lock, 1, __ATOMIC_ACQUIRE)) { }
    if (!g_exe_patched && g_exe_patch_attempts < 2) {
        g_exe_patch_attempts++;
        g_exe_patched = apply_exe_patches();
    }
    __atomic_store_n(&g_exe_patch_lock, 0, __ATOMIC_RELEASE);
}

typedef long long (__stdcall *zstd_decompress_fn)(void*, unsigned int, void*, unsigned int, void*, void*, void*);

// Replacement for the engine's zstd decompressor: run the original through the
// trampoline, then patch the decompressed page in place.
static long long __stdcall zstd_hook(void* src, unsigned int src_size, void* dst, unsigned int dst_size,
                                     void* zstd_arg1, void* zstd_arg2, void* zstd_arg3) {
    if (!g_exe_patched) ensure_exe_patches();
    long long result = ((zstd_decompress_fn)g_zstd_trampoline)(src, src_size, dst, dst_size, zstd_arg1, zstd_arg2, zstd_arg3);
    // dst_size is the destination capacity; the return value is the decompressed
    // byte count. A negative result is a zstd error, so treat it as a full page.
    unsigned int page_len = dst_size;
    if (result >= 0 && (unsigned long long)result <= dst_size) page_len = (unsigned int)result;
#if DEBUG_BUILD
    // The first page proves the capacity/length assumption in the log; if a
    // run reports result == 1, this hook must fall back to dst_size.
    static int sizes_logged;
    if (!sizes_logged && dst) {
        sizes_logged = 1;
        char line[96]; char* out = line;
        out = append_str(out, "zstd: result="); out = append_dec(out, (QWORD)result);
        out = append_str(out, " capacity="); out = append_dec(out, dst_size);
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
#endif
    if (dst && page_len) {
#if DEBUG_BUILD
        dump_interesting_page((const unsigned char*)dst, page_len);
#endif
        apply_rules((unsigned char*)dst, page_len);
    }
    return result;
}

// Overwrite the first `prologue_len` bytes at `target` with `mov rax, hook;
// jmp rax`, after copying them plus a jump back into a fresh trampoline.
static int install_trampoline_hook(QWORD target, void* hook, int prologue_len, void** trampoline_out) {
    unsigned char* code = (unsigned char*)target;
    if (prologue_len < 12) return 0;
    void* mem = VirtualAlloc(0, 64, 0x3000, PAGE_EXECUTE_READWRITE);
    if (!mem) {
        log_line("hook: install failed, VirtualAlloc failed");
        return 0;
    }
    unsigned char* trampoline = (unsigned char*)mem;
    for (int i = 0; i < prologue_len; i++) trampoline[i] = code[i];
    trampoline[prologue_len] = 0x48; trampoline[prologue_len + 1] = 0xB8;
    *(QWORD*)(trampoline + prologue_len + 2) = (QWORD)(target + prologue_len);
    trampoline[prologue_len + 10] = 0xFF; trampoline[prologue_len + 11] = 0xE0;
    DWORD old_protect = 0;
    if (!VirtualProtect(code, prologue_len, PAGE_EXECUTE_READWRITE, &old_protect)) {
        VirtualFree(mem, 0, MEM_RELEASE);
        log_line("hook: install failed, VirtualProtect failed");
        return 0;
    }
    code[0] = 0x48; code[1] = 0xB8;
    *(QWORD*)(code + 2) = (QWORD)hook;
    code[10] = 0xFF; code[11] = 0xE0;
    for (int i = 12; i < prologue_len; i++) code[i] = 0x90;
    VirtualProtect(code, prologue_len, old_protect, &old_protect);
    FlushInstructionCache(GetCurrentProcess(), code, prologue_len);
    *trampoline_out = mem;
    return 1;
}

// Log whether the zstd hook went in; a skip means an unsupported exe build.
static void log_zstd_hook_result(int installed) {
    log_line(installed ? "hook: zstd ok" : "hook: zstd SKIP (unsupported exe build)");
}

// Check the known 14-byte prologue at the hardcoded RVA before hooking, so a
// different build is skipped instead of corrupted.
static int install_zstd_hook(void) {
    if (g_zstd_hook_installed) return 1;
    unsigned char* code = (unsigned char*)g_game_base + 0x31d380;
    static const unsigned char prologue[14] = {0x41,0x57,0x41,0x56,0x41,0x54,0x56,0x57,0x55,0x53,0x48,0x83,0xec,0x40};
    for (int i = 0; i < 14; i++) {
        if (code[i] != prologue[i]) { log_zstd_hook_result(0); return 0; }
    }
    if (!install_trampoline_hook((QWORD)code, (void*)zstd_hook, 14, (void**)&g_zstd_trampoline)) return 0;  // reason already logged
    g_zstd_hook_installed = 1;
    log_zstd_hook_result(1);
    return 1;
}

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
            if (real_dll) fn = (direct_input_create_fn)GetProcAddress(real_dll, "DirectInput8Create");
        }
    }
    if (fn) return fn(instance, version, iid, out, outer);
    return (HRESULT)0x80004005;
}

// Attach: open the log next to the DLL, hook zstd, apply exe patches, load
// rules. Detach: log the dump counters and how many rules ever matched.
BOOL __stdcall DllMain(HINSTANCE self, DWORD reason, LPVOID reserved) {
    (void)reserved;
    if (reason == DLL_PROCESS_DETACH) {
        char line[128]; char* out = line;
#if DEBUG_BUILD
        out = append_str(out, "dumps: json="); out = append_dec(out, g_dump_json);
        out = append_str(out, " bin="); out = append_dec(out, g_dump_bin);
        out = append_str(out, " patched="); out = append_dec(out, g_dump_patched);
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
        out = line;
#endif
        out = append_str(out, "matched "); out = append_dec(out, g_rule_match_total);
        out = append_str(out, "/"); out = append_dec(out, g_rule_count); out = append_str(out, " rules");
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
        return 1;
    }
    if (reason != DLL_PROCESS_ATTACH) return 1;
    g_game_base = (char*)GetModuleHandleW((const WCHAR*)0);
    g_self_module = self;
    if (!is_game_process()) return 1;

    WCHAR log_path[300]; DWORD path_len = GetModuleFileNameW(self, log_path, 300);
    if (path_len && path_len < 280) {
        append_wide_ascii(dll_dir_end(log_path), "dinput8_log.txt");
        g_log_file = CreateFileW(log_path, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0);
        if (g_log_file == INVALID_HANDLE_VALUE) g_log_file = 0;
    }
    if (g_log_file) {
        char line[96]; char* out = line;
        out = append_str(out, g_banner);
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
    install_zstd_hook();
    ensure_exe_patches();
    load_rules();
    return 1;
}
