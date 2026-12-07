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

#ifndef PROFILE_BUILD
#define PROFILE_BUILD 0
#endif

static HMODULE g_self_module;      // this DLL, for the debug patches/dumps folders
static int g_zstd_hook_installed;
static void* g_zstd_trampoline;    // original 14 prologue bytes + jump back

ByteRule g_rules[MAX_RULES];
int g_rule_count;
int g_rules_loaded;
unsigned char g_rule_already_logged[MAX_RULES];  // one "match:" line per rule
unsigned char g_rule_gate_seen[MAX_RULES];       // page= gate passed at least once
int g_rule_match_total;

#if PROFILE_BUILD
// In-memory profiling for bin/dinput8_profile.dll. Release-shaped rules and no
// page dumps; counters are aggregated in memory and printed only by
// report_shutdown, so nothing is written to disk while the game runs.
#define PROFILE_SECONDS 900
#define PROFILE_CALLERS 8

struct ProfileSecond {
    unsigned long long calls;
    unsigned long long bytes;
    unsigned long long decomp_us;
    unsigned long long apply_us;
    unsigned long long apply_max_us;
};

struct ProfileState {
    unsigned long long start_ms;
    unsigned long long total_calls;
    unsigned long long total_bytes;
    unsigned long long total_decomp_us;
    unsigned long long total_apply_us;
    unsigned long long total_apply_max_us;
    unsigned long long pages_with_hits;
    unsigned long long rule_hits[MAX_RULES];
    unsigned long long rule_gate_passes[MAX_RULES];
    unsigned long long gate_rule_skips;
    unsigned long long gate_pages_passed;
    unsigned long long gate_pages_skipped;
    unsigned long long size_buckets[7];
    unsigned long long caller_rva[PROFILE_CALLERS];
    unsigned long long caller_calls[PROFILE_CALLERS];
    ProfileSecond seconds[PROFILE_SECONDS];
    unsigned long long seconds_wrapped;  // a second reached past the ring
};

static ProfileState g_profile;     // zero-initialized by the static allocator
static long long g_profile_freq;   // QPC ticks per second, set at install

static long long profile_now_us(void) {
    if (!g_profile_freq) return 0;
    LARGE_INTEGER now;
    QueryPerformanceCounter(&now);
    return (now.QuadPart / g_profile_freq) * 1000000LL +
           (now.QuadPart % g_profile_freq) * 1000000LL / g_profile_freq;
}

static void profile_note_max(unsigned long long* slot, unsigned long long value) {
    unsigned long long current = __atomic_load_n(slot, __ATOMIC_RELAXED);
    while (value > current &&
           !__atomic_compare_exchange_n(slot, &current, value, 0,
                                        __ATOMIC_RELAXED, __ATOMIC_RELAXED)) { }
}

// Keep the first handful of distinct wrapper call sites, as RVAs from the game
// base, so burst traffic can be attributed to a caller without guessing.
static void profile_note_caller(const void* caller) {
    const unsigned char* base = (const unsigned char*)game_image_base();
    if (!base || !caller) return;
    unsigned long long rva = (unsigned long long)((const unsigned char*)caller - base);
    for (int i = 0; i < PROFILE_CALLERS; i++) {
        unsigned long long known = __atomic_load_n(&g_profile.caller_rva[i], __ATOMIC_RELAXED);
        if (known == rva) {
            __atomic_add_fetch(&g_profile.caller_calls[i], 1, __ATOMIC_RELAXED);
            return;
        }
        if (!known) {
            unsigned long long expected = 0;
            if (__atomic_compare_exchange_n(&g_profile.caller_rva[i], &expected, rva, 0,
                                            __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
                __atomic_add_fetch(&g_profile.caller_calls[i], 1, __ATOMIC_RELAXED);
                return;
            }
            if (__atomic_load_n(&g_profile.caller_rva[i], __ATOMIC_RELAXED) == rva) {
                __atomic_add_fetch(&g_profile.caller_calls[i], 1, __ATOMIC_RELAXED);
                return;
            }
        }
    }
}

static void profile_record(unsigned int len, long long decomp_us, long long apply_us,
                           unsigned int hits, const void* caller) {
    if (decomp_us < 0) decomp_us = 0;
    if (apply_us < 0) apply_us = 0;
    unsigned long long now = GetTickCount64();
    unsigned long long second = (now - g_profile.start_ms) / 1000;
    if (second >= PROFILE_SECONDS)
        __atomic_store_n(&g_profile.seconds_wrapped, 1, __ATOMIC_RELAXED);
    ProfileSecond* slot = &g_profile.seconds[second % PROFILE_SECONDS];
    __atomic_add_fetch(&slot->calls, 1, __ATOMIC_RELAXED);
    __atomic_add_fetch(&slot->bytes, len, __ATOMIC_RELAXED);
    __atomic_add_fetch(&slot->decomp_us, (unsigned long long)decomp_us, __ATOMIC_RELAXED);
    __atomic_add_fetch(&slot->apply_us, (unsigned long long)apply_us, __ATOMIC_RELAXED);
    profile_note_max(&slot->apply_max_us, (unsigned long long)apply_us);

    __atomic_add_fetch(&g_profile.total_calls, 1, __ATOMIC_RELAXED);
    __atomic_add_fetch(&g_profile.total_bytes, len, __ATOMIC_RELAXED);
    __atomic_add_fetch(&g_profile.total_decomp_us, (unsigned long long)decomp_us, __ATOMIC_RELAXED);
    __atomic_add_fetch(&g_profile.total_apply_us, (unsigned long long)apply_us, __ATOMIC_RELAXED);
    profile_note_max(&g_profile.total_apply_max_us, (unsigned long long)apply_us);
    if (hits) __atomic_add_fetch(&g_profile.pages_with_hits, 1, __ATOMIC_RELAXED);

    unsigned int bucket;
    if (len < 1024) bucket = 0;
    else if (len < 4096) bucket = 1;
    else if (len < 16384) bucket = 2;
    else if (len < 32768) bucket = 3;
    else if (len < 65536) bucket = 4;
    else if (len == 65536) bucket = 5;
    else bucket = 6;
    __atomic_add_fetch(&g_profile.size_buckets[bucket], 1, __ATOMIC_RELAXED);
    profile_note_caller(caller);
}

static void profile_report(void) {
    unsigned long long calls = __atomic_load_n(&g_profile.total_calls, __ATOMIC_RELAXED);
    if (!calls) { log_line("profile: no decompression calls observed"); return; }
    char line[256]; char* out = line;
    out = append_str(out, "profile: calls="); out = append_dec(out, calls);
    out = append_str(out, " bytes="); out = append_dec(out, __atomic_load_n(&g_profile.total_bytes, __ATOMIC_RELAXED));
    out = append_str(out, " decomp_us="); out = append_dec(out, __atomic_load_n(&g_profile.total_decomp_us, __ATOMIC_RELAXED));
    out = append_str(out, " apply_us="); out = append_dec(out, __atomic_load_n(&g_profile.total_apply_us, __ATOMIC_RELAXED));
    out = append_str(out, " apply_max_us="); out = append_dec(out, __atomic_load_n(&g_profile.total_apply_max_us, __ATOMIC_RELAXED));
    out = append_str(out, " pages_with_hits="); out = append_dec(out, __atomic_load_n(&g_profile.pages_with_hits, __ATOMIC_RELAXED));
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));

    for (int i = 0; i < PROFILE_CALLERS; i++) {
        unsigned long long rva = __atomic_load_n(&g_profile.caller_rva[i], __ATOMIC_RELAXED);
        if (!rva) continue;
        out = line;
        out = append_str(out, "profile caller rva="); out = append_hex(out, rva);
        out = append_str(out, " calls="); out = append_dec(out, __atomic_load_n(&g_profile.caller_calls[i], __ATOMIC_RELAXED));
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }

    static const char* size_labels[7] = {
        "lt1k", "lt4k", "lt16k", "lt32k", "lt64k", "eq64k", "gt64k"
    };
    out = line;
    out = append_str(out, "profile sizes");
    for (int i = 0; i < 7; i++) {
        *out++ = ' ';
        out = append_str(out, size_labels[i]);
        *out++ = '=';
        out = append_dec(out, __atomic_load_n(&g_profile.size_buckets[i], __ATOMIC_RELAXED));
    }
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));

    unsigned long long gate_passes_total = 0;
    for (int i = 0; i < g_rule_count; i++)
        gate_passes_total += __atomic_load_n(&g_profile.rule_gate_passes[i], __ATOMIC_RELAXED);
    out = line;
    out = append_str(out, "profile gate pages_passed=");
    out = append_dec(out, __atomic_load_n(&g_profile.gate_pages_passed, __ATOMIC_RELAXED));
    out = append_str(out, " pages_skipped=");
    out = append_dec(out, __atomic_load_n(&g_profile.gate_pages_skipped, __ATOMIC_RELAXED));
    out = append_str(out, " rule_passes="); out = append_dec(out, gate_passes_total);
    out = append_str(out, " rule_skips=");
    out = append_dec(out, __atomic_load_n(&g_profile.gate_rule_skips, __ATOMIC_RELAXED));
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));

    for (int i = 0; i < g_rule_count; i++) {
        unsigned long long hits = __atomic_load_n(&g_profile.rule_hits[i], __ATOMIC_RELAXED);
        unsigned long long gate_passes =
            __atomic_load_n(&g_profile.rule_gate_passes[i], __ATOMIC_RELAXED);
        if (!hits && !gate_passes) continue;
        out = line;
        out = append_str(out, "profile rule=["); out = append_dec(out, i); out = append_str(out, "] ");
        out = append_str(out, g_rules[i].name);
        out = append_str(out, " hits="); out = append_dec(out, hits);
        out = append_str(out, " gate="); out = append_dec(out, gate_passes);
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }

    // Seconds are a 900-entry ring: after 15 minutes a later second is added to
    // an earlier slot, so the per-second lines below are mixed.
    if (__atomic_load_n(&g_profile.seconds_wrapped, __ATOMIC_RELAXED)) {
        out = line;
        out = append_str(out, "profile: per-second ring wrapped at ");
        out = append_dec(out, PROFILE_SECONDS);
        out = append_str(out, " s; later seconds merged into earlier slots");
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
    for (int i = 0; i < PROFILE_SECONDS; i++) {
        ProfileSecond* slot = &g_profile.seconds[i];
        unsigned long long slot_calls = __atomic_load_n(&slot->calls, __ATOMIC_RELAXED);
        if (!slot_calls) continue;
        out = line;
        out = append_str(out, "profile sec="); out = append_dec(out, (ULONGLONG)i);
        out = append_str(out, " calls="); out = append_dec(out, slot_calls);
        out = append_str(out, " bytes="); out = append_dec(out, __atomic_load_n(&slot->bytes, __ATOMIC_RELAXED));
        out = append_str(out, " decomp_us="); out = append_dec(out, __atomic_load_n(&slot->decomp_us, __ATOMIC_RELAXED));
        out = append_str(out, " apply_us="); out = append_dec(out, __atomic_load_n(&slot->apply_us, __ATOMIC_RELAXED));
        out = append_str(out, " max_us="); out = append_dec(out, __atomic_load_n(&slot->apply_max_us, __ATOMIC_RELAXED));
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
}
#endif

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
    unsigned int page_len = 0, page_off = 0;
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
            else if (!strncmp(line, "page=", 5)) {
                const char* digits = line + 5;
                unsigned int length = 0, offset = 0;
                while (*digits >= '0' && *digits <= '9') length = length * 10 + (unsigned int)(*digits++ - '0');
                if (*digits++ != ',') return 0;
                while (*digits >= '0' && *digits <= '9') offset = offset * 10 + (unsigned int)(*digits++ - '0');
                if (*digits) return 0;
                page_len = length;
                page_off = offset;
            }
        }
        line = line_end;
    }
    if (!find_len || !replace_len || find_len != replace_len || find_len > 0x100000 || g_rule_count >= MAX_RULES) return 0;
    if (page_len && (page_len > 65536 || (unsigned long long)page_off + find_len > page_len)) return 0;
    unsigned char* find_copy = (unsigned char*)VirtualAlloc(0, find_len, 0x3000, PAGE_READWRITE);
    unsigned char* replace_copy = (unsigned char*)VirtualAlloc(0, replace_len, 0x3000, PAGE_READWRITE);
    if (!find_copy || !replace_copy) return 0;
    memcpy(find_copy, find_data, find_len);
    memcpy(replace_copy, replace_data, replace_len);
    ByteRule* rule = &g_rules[g_rule_count];
    rule->find = find_copy;
    rule->replace = replace_copy;
    rule->size = find_len;
    rule->page_len = page_len;
    rule->page_off = page_off;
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
        if (g_rules[i].page_len) {
            out = append_str(out, " page="); out = append_dec(out, g_rules[i].page_len);
            *out++ = ','; out = append_dec(out, g_rules[i].page_off);
        } else {
            out = append_str(out, " ungated");
        }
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
        g_rules[i].page_len = g_baked_rules[i].page_len;
        g_rules[i].page_off = g_baked_rules[i].page_off;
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

// The find patterns start with the 16-byte object GUID, which is enough to
// recognise the rule's page without scanning it.
#define RULE_GATE_BYTES 16

// page_len 0 means no gate (debug-only hand rules) and scans every page.
static int rule_page_matches(const ByteRule* rule, const unsigned char* page, unsigned int len) {
    if (!rule->page_len) return 1;
    if (len != rule->page_len) return 0;
    if (rule->page_off + rule->size > len) return 0;
    unsigned int prefix = rule->size < RULE_GATE_BYTES ? rule->size : RULE_GATE_BYTES;
    return memcmp(page + rule->page_off, rule->find, prefix) == 0;
}

// Replace every occurrence of each rule whose page gate matches. The first hit
// per rule is logged once; debug builds log every hit and dump the patched
// page. The page hash is computed lazily, only when a rule actually matched.
unsigned int apply_rules(unsigned char* page, unsigned int len) {
    load_rules();
    if (!g_rule_count) return 0;
    unsigned long long page_hash = 0;
    int have_hash = 0;
    unsigned int hits_total = 0;
#if PROFILE_BUILD
    int page_had_gated_rule = 0;
    int page_gate_passed = 0;
#endif
    for (int i = 0; i < g_rule_count; i++) {
        ByteRule* rule = &g_rules[i];
        if (rule->page_len) {
#if PROFILE_BUILD
            page_had_gated_rule = 1;
#endif
            if (!rule_page_matches(rule, page, len)) {
#if PROFILE_BUILD
                __atomic_add_fetch(&g_profile.gate_rule_skips, 1, __ATOMIC_RELAXED);
#endif
                continue;
            }
            __atomic_store_n(&g_rule_gate_seen[i], 1, __ATOMIC_RELAXED);
#if PROFILE_BUILD
            page_gate_passed = 1;
            __atomic_add_fetch(&g_profile.rule_gate_passes[i], 1, __ATOMIC_RELAXED);
#endif
        }
        unsigned int hits = 0, first_offset = 0;
        unsigned char* cursor = page;
        unsigned int remaining = len;
        for (;;) {
            unsigned char* hit = find_bytes(cursor, remaining, rule->find, rule->size);
            if (!hit) break;
            if (!hits) first_offset = (unsigned int)(hit - page);
            // First replacement on the page: hash it while still unmodified,
            // so the logged page= always names the page the loader delivered.
            if (!have_hash) { page_hash = fnv1a64(page, len); have_hash = 1; }
            memcpy(hit, rule->replace, rule->size);
            hits++;
            cursor = hit + rule->size;
            remaining = len - (unsigned int)(cursor - page);
        }
        if (!hits) continue;
        hits_total += hits;
#if PROFILE_BUILD
        __atomic_add_fetch(&g_profile.rule_hits[i], hits, __ATOMIC_RELAXED);
#endif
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
#if PROFILE_BUILD
    if (page_had_gated_rule) {
        if (page_gate_passed)
            __atomic_add_fetch(&g_profile.gate_pages_passed, 1, __ATOMIC_RELAXED);
        else
            __atomic_add_fetch(&g_profile.gate_pages_skipped, 1, __ATOMIC_RELAXED);
    }
#endif
#if DEBUG_BUILD
    if (hits_total) dump_patched_page(page, len);
#endif
    return hits_total;
}

typedef long long (__stdcall *zstd_decompress_fn)(void*, unsigned int, void*, unsigned int, void*, void*, void*);

// Replacement for the engine's zstd decompressor: run the original through the
// trampoline, then patch the decompressed page in place.
static long long __stdcall zstd_hook(void* src, unsigned int src_size, void* dst, unsigned int dst_size,
                                     void* zstd_arg1, void* zstd_arg2, void* zstd_arg3) {
    ensure_aspect_hooks();
#if PROFILE_BUILD
    long long profile_start = profile_now_us();
#endif
    long long result = ((zstd_decompress_fn)g_zstd_trampoline)(src, src_size, dst, dst_size, zstd_arg1, zstd_arg2, zstd_arg3);
#if PROFILE_BUILD
    long long profile_decompressed = profile_now_us();
#endif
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
#if PROFILE_BUILD
        long long apply_start = profile_now_us();
        unsigned int hits = apply_rules((unsigned char*)dst, page_len);
        long long apply_end = profile_now_us();
        profile_record(page_len, profile_decompressed - profile_start,
                       apply_end - apply_start, hits, __builtin_return_address(0));
#else
        apply_rules((unsigned char*)dst, page_len);
#endif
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
#if PROFILE_BUILD
    LARGE_INTEGER freq;
    if (QueryPerformanceFrequency(&freq)) g_profile_freq = freq.QuadPart;
    g_profile.start_ms = GetTickCount64();
#endif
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

    int gated_rules = 0, passed_rules = 0;
    for (int i = 0; i < g_rule_count; i++) {
        if (!g_rules[i].page_len) continue;
        gated_rules++;
        if (__atomic_load_n(&g_rule_gate_seen[i], __ATOMIC_RELAXED)) {
            passed_rules++;
            continue;
        }
#if DEBUG_BUILD || PROFILE_BUILD
        out = line;
        out = append_str(out, "gate: ["); out = append_dec(out, i); out = append_str(out, "] ");
        out = append_str(out, g_rules[i].name);
        out = append_str(out, " matched no page this run");
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
#endif
    }
    if (gated_rules) {
        out = line;
        out = append_str(out, "gate: passed "); out = append_dec(out, passed_rules);
        out = append_str(out, "/"); out = append_dec(out, gated_rules);
        out = append_str(out, " rules");
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
#if PROFILE_BUILD
    profile_report();
#endif
}
