// Zstd decompressor hook. The patch runs at the engine's decompressor, after
// it writes the decompressed page and before the loader consumes it.
#include "zstd_hook.h"
#include "main.h"
#include "aspect_ratio_fix.h"
#include "utils.h"
#include "Hooking.Patterns.h"
#include <string.h>

#if !DEBUG_BUILD
#include "rules_baked.h"
#endif

static HMODULE g_self_module;      // this DLL, for the debug patches/dumps folders
static int g_zstd_hook_installed;
static void* g_zstd_trampoline;    // original 14 prologue bytes + jump back

ByteRule g_rules[MAX_RULES];
int g_rule_count;
int g_rules_loaded;
unsigned char g_rule_already_logged[MAX_RULES];  // one "match:" line per rule
int g_rule_match_total;

#if DEBUG_BUILD
static int g_dump_json, g_dump_bin, g_dump_patched;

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
        unsigned int line_len = (unsigned int)strlen(line);
        while (line_len && (line[line_len - 1] == '\r' || line[line_len - 1] == ' ' || line[line_len - 1] == '\t')) line[--line_len] = 0;
        if (line[0] && line[0] != '#') {
            if (!strncmp(line, "find=", 5)) find_len = (unsigned int)base64_decode(line + 5, find_data, sizeof(find_data));
            else if (!strncmp(line, "replace=", 8)) replace_len = (unsigned int)base64_decode(line + 8, replace_data, sizeof(replace_data));
        }
        line = line_end;
    }
    if (!find_len || !replace_len || find_len != replace_len || find_len > 0x100000 || g_rule_count >= MAX_RULES) return 0;
    unsigned char* find_copy = (unsigned char*)VirtualAlloc(0, find_len, 0x3000, PAGE_READWRITE);
    unsigned char* replace_copy = (unsigned char*)VirtualAlloc(0, replace_len, 0x3000, PAGE_READWRITE);
    if (!find_copy || !replace_copy) return 0;
    memcpy(find_copy, find_data, find_len);
    memcpy(replace_copy, replace_data, replace_len);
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

// Fill g_rules once: debug builds scan patches\*.rule next to this DLL, release
// builds copy the baked arrays.
void load_rules(void) {
    if (g_rules_loaded) return;
    g_rules_loaded = 1;
#if DEBUG_BUILD
    WCHAR search_path[300];
    DWORD path_len = GetModuleFileNameW(g_self_module, search_path, 300);
    if (!path_len || path_len >= 250) { log_rule_list("folder (dll path)"); return; }
    WCHAR* dir_end = dll_dir_end(search_path);
    append_wide_ascii(dir_end, "patches\\*.rule");
    WIN32_FIND_DATAW found;
    HANDLE find_handle = FindFirstFileW(search_path, &found);
    if (!find_handle || find_handle == INVALID_HANDLE_VALUE) { log_rule_list("folder (missing)"); return; }
    do {
        if (found.cFileName[0] == '.') continue;
        // 249-unit dir + "patches\" + 200-unit file name + NUL.
        WCHAR rule_path[560];
        unsigned int dir_len = (unsigned int)(dir_end - search_path);
        memcpy(rule_path, search_path, dir_len * sizeof(WCHAR));
        WCHAR* path_out = append_wide_ascii(rule_path + dir_len, "patches\\");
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
    return find_bytes(page, len, (const unsigned char*)text, (unsigned int)strlen(text)) != 0;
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
void apply_rules(unsigned char* page, unsigned int len) {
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
            memcpy(hit, rule->replace, rule->size);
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

typedef long long (__stdcall *zstd_decompress_fn)(void*, unsigned int, void*, unsigned int, void*, void*, void*);

// Replacement for the engine's zstd decompressor: run the original through the
// trampoline, then patch the decompressed page in place.
static long long __stdcall zstd_hook(void* src, unsigned int src_size, void* dst, unsigned int dst_size,
                                     void* zstd_arg1, void* zstd_arg2, void* zstd_arg3) {
    ensure_aspect_hooks();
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
        out = append_str(out, "zstd: result="); out = append_dec(out, (ULONGLONG)result);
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
static int install_trampoline_hook(DWORD64 target, void* hook, int prologue_len, void** trampoline_out) {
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
    *(DWORD64*)(trampoline + prologue_len + 2) = (DWORD64)(target + prologue_len);
    trampoline[prologue_len + 10] = 0xFF; trampoline[prologue_len + 11] = 0xE0;
    DWORD old_protect = 0;
    if (!VirtualProtect(code, prologue_len, PAGE_EXECUTE_READWRITE, &old_protect)) {
        VirtualFree(mem, 0, MEM_RELEASE);
        log_line("hook: install failed, VirtualProtect failed");
        return 0;
    }
    code[0] = 0x48; code[1] = 0xB8;
    *(DWORD64*)(code + 2) = (DWORD64)hook;
    code[10] = 0xFF; code[11] = 0xE0;
    for (int i = 12; i < prologue_len; i++) code[i] = 0x90;
    VirtualProtect(code, prologue_len, old_protect, &old_protect);
    FlushInstructionCache(GetCurrentProcess(), code, prologue_len);
    *trampoline_out = mem;
    return 1;
}

// Log the signature scan result: the site count, or the found RVA on success.
static void log_zstd_hook_result(unsigned int matches, const unsigned char* target) {
    char line[96]; char* out = line;
    if (matches == 1) {
        out = append_str(out, "hook: zstd ok rva=");
        out = append_hex(out, (ULONGLONG)(target - (const unsigned char*)game_image_base()));
    } else {
        out = append_str(out, "hook: zstd SKIP (signature matches=");
        out = append_dec(out, matches);
        *out++ = ')';
    }
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

// Entry signature of the zstd wrapper: the 14-byte prologue followed by the
// argument moves. The prologue alone matches hundreds of other functions.
static const char zstd_signature[] =
    "41 57 41 56 41 54 56 57 55 53 48 83 EC 40 "
    "44 89 CD 4D 89 C7 89 D3 49 89 CE";

// Find the wrapper by signature and hook its entry. The scan covers the
// mapped game module, so no RVA is assumed.
void install_zstd_hook(HMODULE self) {
    g_self_module = self;
    if (g_zstd_hook_installed) return;
    hook::pattern pattern(game_image_base(), zstd_signature);
    unsigned int matches = (unsigned int)pattern.size();
    if (matches != 1) { log_zstd_hook_result(matches, 0); return; }
    unsigned char* code = pattern.get(0).get<unsigned char>();
    if (!install_trampoline_hook((DWORD64)code, (void*)zstd_hook, 14, (void**)&g_zstd_trampoline)) return;  // reason already logged
    g_zstd_hook_installed = 1;
    log_zstd_hook_result(1, code);
}

// Log the dump counters (debug builds) and how many rules ever matched.
// Called from DllMain on DLL_PROCESS_DETACH.
void report_shutdown(void) {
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
}
