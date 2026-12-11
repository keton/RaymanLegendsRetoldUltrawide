#include "../src/utils.h"
#include "../src/zstd_hook.h"
#include "../src/zstd_hook_debug.h"
#include "../src/main.h"
#include "../src/aspect_ratio_fix.h"
#include "../src/cinematic_watch.h"
#include <string.h>

// zstd_hook.cpp owns the rule engine but also references the hook stack. Stub
// those symbols so this test does not link SafetyHook or Zydis.
char* game_image_base(void) { return 0; }
void ensure_aspect_hooks(void) { }
void ensure_movie_hook(void) { }

// Literal ASCII search over a page, the same primitive the proxy uses.
static int contains_text(const unsigned char* page, unsigned int len, const char* text) {
    return find_bytes(page, len, (const unsigned char*)text, (unsigned int)strlen(text)) != 0;
}

// Load page.json, the single-rule fixture written by the c_rule CTest.
static int read_page_file(unsigned char** out, DWORD* out_len) {
    HANDLE file = CreateFileW(L"page.json", GENERIC_READ, FILE_SHARE_READ, 0, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, 0);
    if (!file || file == INVALID_HANDLE_VALUE) return 0;
    unsigned char* page = (unsigned char*)VirtualAlloc(0, 1 << 20, 0x3000, PAGE_READWRITE);
    if (!page) { CloseHandle(file); return 0; }
    DWORD got = 0, total = 0;
    while (ReadFile(file, page + total, (1 << 20) - total, &got, 0) && got) total += got;
    CloseHandle(file);
    if (!total) { VirtualFree(page, 0, 0x8000); return 0; }
    *out = page;
    *out_len = total;
    return 1;
}

// Replace the baked rules with direct in-memory rules. This keeps the
// overlap/order cases independent of the generated header.
static void reset_rules(void) {
    g_rules_loaded = 1;
    g_rule_count = 0;
    g_rule_match_total = 0;
    for (int i = 0; i < MAX_RULES; i++) g_rule_already_logged[i] = 0;
    for (int i = 0; i < MAX_RULES; i++) g_rule_gate_seen[i] = 0;
}

static void add_rule(const char* find, const char* replace, const char* name) {
    ByteRule* rule = &g_rules[g_rule_count];
    rule->find = (const unsigned char*)find;
    rule->replace = (const unsigned char*)replace;
    rule->size = (unsigned int)strlen(find);
    rule->page_len = 0;
    rule->page_off = 0;
    int len = 0;
    for (; name[len] && len < 47; len++) rule->name[len] = name[len];
    rule->name[len] = 0;
    g_rule_count++;
}

// Build the dump name the debug DLL uses for `data`.
static void dump_name(char* out, const unsigned char* data, unsigned int len) {
    char* p = out;
    p = append_str(p, "page_"); p = append_dec(p, len);
    p = append_str(p, "_"); p = append_hex(p, fnv1a64(data, len));
    p = append_str(p, ".json"); *p = 0;
}

// True when dinput8_log.txt contains `needle`.
static int log_contains(const char* needle) {
    HANDLE log = CreateFileW(L"dinput8_log.txt", GENERIC_READ,
                             FILE_SHARE_READ | FILE_SHARE_WRITE, 0,
                             OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, 0);
    if (!log || log == INVALID_HANDLE_VALUE) return 0;
    char text[4096]; DWORD len = 0;
    ReadFile(log, text, sizeof(text) - 1, &len, 0);
    CloseHandle(log);
    text[len] = 0;
    return strstr(text, needle) != 0;
}

// Apply the current rules to `input` and require `expected` present and
// `forbidden` absent.
static int apply_case(const char* input, const char* expected, const char* forbidden) {
    unsigned int len = (unsigned int)strlen(input);
    unsigned char* page = (unsigned char*)VirtualAlloc(0, len ? len : 1, 0x3000, PAGE_READWRITE);
    if (!page) return 0;
    memcpy(page, input, len);
    apply_rules(page, len);
    int ok = contains_text(page, len, expected);
    if (forbidden) ok = ok && !contains_text(page, len, forbidden);
    VirtualFree(page, 0, 0x8000);
    return ok;
}

int main(void) {
    log_open_next_to_module((HMODULE)GetModuleHandleW(0));
    unsigned char* page = 0;
    DWORD total = 0;
    if (!read_page_file(&page, &total)) return 2;
    reset_rules();
    add_rule("TOKEN", "PATCH", "fixture");
    apply_rules(page, total);
    int ok = contains_text(page, total, "PATCH") && !contains_text(page, total, "TOKEN");
    VirtualFree(page, 0, 0x8000);
    if (!ok) return 3;

    reset_rules();
    add_rule("AAA", "111", "a");
    add_rule("BBB", "222", "b");
    if (!apply_case("AAA---BBB", "111---222", "AAA")) return 4;
    if (g_rule_match_total != 2) return 5;

    reset_rules();
    add_rule("01234", "aaaaa", "a");
    add_rule("23456", "bbbbb", "b");
    if (!apply_case("0123456789", "aaaaa56789", "23456")) return 6;
    if (g_rule_match_total != 1) return 7;

    reset_rules();
    add_rule("23456", "bbbbb", "b");
    add_rule("01234", "aaaaa", "a");
    if (!apply_case("0123456789", "01bbbbb789", "01234")) return 8;
    if (g_rule_match_total != 1) return 9;

    reset_rules();
    add_rule("zzz", "yyy", "miss");
    if (!apply_case("0123456789", "0123456789", "yyy")) return 10;
    if (g_rule_match_total != 0) return 11;

    // Matching page length and anchor offset applies the rule.
    reset_rules();
    add_rule("01234", "aaaaa", "gated");
    g_rules[0].page_len = 10; g_rules[0].page_off = 0;
    if (!apply_case("0123456789", "aaaaa56789", "01234")) return 12;
    if (!g_rule_gate_seen[0]) return 13;

    // Wrong page length: the rule must be skipped.
    reset_rules();
    add_rule("01234", "aaaaa", "gated");
    g_rules[0].page_len = 11; g_rules[0].page_off = 0;
    if (!apply_case("0123456789", "0123456789", "aaaaa")) return 14;
    if (g_rule_gate_seen[0]) return 15;

    // Wrong anchor position: the rule must be skipped.
    reset_rules();
    add_rule("01234", "aaaaa", "gated");
    g_rules[0].page_len = 10; g_rules[0].page_off = 1;
    if (!apply_case("0123456789", "0123456789", "aaaaa")) return 16;

    // A gate at a later offset still applies the rule.
    reset_rules();
    add_rule("01234", "aaaaa", "gated");
    g_rules[0].page_len = 11; g_rules[0].page_off = 3;
    if (!apply_case("xxx01234yyy", "xxxaaaaayyy", "01234")) return 17;

    // The match log's page= hash must name the page before any replacement.
    reset_rules();
    add_rule("01234", "aaaaa", "hash");
    g_rules[0].page_len = 10; g_rules[0].page_off = 0;
    unsigned char hash_page[10];
    memcpy(hash_page, "0123456789", 10);
    unsigned long long expected_hash = fnv1a64(hash_page, 10);
    if (apply_rules(hash_page, 10) != 1) return 18;
    char expected[32]; char* out = expected;
    out = append_str(out, "page="); out = append_hex(out, expected_hash); *out = 0;
    log_flush(5000);
    if (!log_contains(expected)) return 19;

    // Movie playback decides the boss aspect when playback ends: intro ->
    // stock, outro -> user display, other movies leave it alone.
    const char* boss_intro = "steambot/baked/art/cinematics/cin0060_grundemordbossintro/render/x.webm";
    const char* boss_outro = "steambot/baked/art/cinematics/cin0070_grundermordbossoutro/render/x.webm";
    const char* other_movie = "steambot/baked/art/cinematics/cin0020_bluedragonintro/render/x.webm";
    if (cinematic_path_action(boss_intro) != 1) return 25;
    if (cinematic_path_action(boss_outro) != -1) return 26;
    if (cinematic_path_action(other_movie) != 0) return 27;

    g_cinematic_stock_aspect.store(0);
    note_movie_path(boss_intro);
    note_movie_path(boss_intro);
    if (g_cinematic_stock_aspect.load() != 0) return 31;  // only after end
    Sleep(300);
    cinematic_frame_tick();
    if (g_cinematic_stock_aspect.load() != 1) return 32;

    // F9 flips the same flag the detection sets.
    if (cinematic_toggle_stock() != 0) return 33;
    if (g_cinematic_stock_aspect.load() != 0) return 34;
    if (cinematic_toggle_stock() != 1) return 35;

    // The outro returns to the user's display as soon as it starts.
    g_cinematic_stock_aspect.store(1);
    note_movie_path(boss_outro);
    if (g_cinematic_stock_aspect.load() != 0) return 37;
    // Its playback end must not re-force anything.
    note_movie_path(boss_outro);
    Sleep(300);
    cinematic_frame_tick();
    if (g_cinematic_stock_aspect.load() != 0) return 38;

    // The subhub lums counter page is the overworld trigger.
    g_cinematic_stock_aspect.store(1);
    unsigned char* gate = (unsigned char*)VirtualAlloc(0, 12474, 0x3000, PAGE_READWRITE);
    if (!gate) return 39;
    memset(gate, 0, 12474);
    memcpy(gate + 11908,
           "\x70\x6b\x45\x4b\x55\x92\xd5\x4d\x82\xfd\xfa\xd2\x3c\x74\x30\x94", 16);
    cinematic_note_level_page(gate, 12474);
    if (g_cinematic_stock_aspect.load() != 0) return 40;
    // Wrong page length must not clear.
    g_cinematic_stock_aspect.store(1);
    cinematic_note_level_page(gate, 12473);
    if (g_cinematic_stock_aspect.load() != 1) return 41;
    VirtualFree(gate, 0, 0x8000);
    g_cinematic_stock_aspect.store(0);

    // Process termination: the writer is gone and its queue lock may be held,
    // so the line must reach the file without flushing the queue.
    log_begin_process_exit();
    log_line("direct: exit write");
    if (!log_contains("direct: exit write")) return 20;

    // Dumps: only SDPX container chunks and PHX* tail chunks are queued.
    // log_flush also waits for the async dump writer.
    g_self_module = (HMODULE)GetModuleHandleW(0);
    unsigned char sdpx[32] = {0};
    memcpy(sdpx, "SDPX", 4);
    unsigned char tail[32] = {0};
    memcpy(tail + 7, "PHXSC", 5);
    unsigned char other[32] = {0};
    memcpy(other, "plain data", 10);
    zstd_hook_observe_page_begin(sdpx, sizeof sdpx);
    zstd_hook_observe_page_begin(tail, sizeof tail);
    zstd_hook_observe_page_begin(other, sizeof other);
    log_flush(5000);

    WCHAR dump_path[300];
    DWORD dump_len = GetModuleFileNameW((HMODULE)GetModuleHandleW(0), dump_path, 300);
    if (!dump_len || dump_len >= 250) return 21;
    WCHAR* dump_file = append_wide_ascii(dll_dir_end(dump_path), "dumps\\json\\");
    char name[80];
    dump_name(name, sdpx, sizeof sdpx);
    append_wide_ascii(dump_file, name);
    if (GetFileAttributesW(dump_path) == INVALID_FILE_ATTRIBUTES) return 22;
    dump_name(name, tail, sizeof tail);
    append_wide_ascii(dump_file, name);
    if (GetFileAttributesW(dump_path) == INVALID_FILE_ATTRIBUTES) return 23;
    dump_name(name, other, sizeof other);
    append_wide_ascii(dump_file, name);
    if (GetFileAttributesW(dump_path) != INVALID_FILE_ATTRIBUTES) return 24;

    return 0;
}
