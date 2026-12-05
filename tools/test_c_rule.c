#include "../src/dinput8_proxy.c"

void __main(void) {}

// Load page.json, the single-rule fixture written by test_c_rule.sh.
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

// Replace the folder-loaded rules with direct in-memory rules. This keeps the
// overlap/order cases independent of filesystem enumeration order.
static void reset_rules(void) {
    g_rules_loaded = 1;
    g_rule_count = 0;
    g_rule_match_total = 0;
    for (int i = 0; i < MAX_RULES; i++) g_rule_already_logged[i] = 0;
}

static void add_rule(const char* find, const char* replace, const char* name) {
    ByteRule* rule = &g_rules[g_rule_count];
    rule->find = (const unsigned char*)find;
    rule->replace = (const unsigned char*)replace;
    rule->size = text_length(find);
    int len = 0;
    for (; name[len] && len < 47; len++) rule->name[len] = name[len];
    rule->name[len] = 0;
    g_rule_count++;
}

// Apply the current rules to `input` and require `expected` present and
// `forbidden` absent.
static int apply_case(const char* input, const char* expected, const char* forbidden) {
    unsigned int len = text_length(input);
    unsigned char* page = (unsigned char*)VirtualAlloc(0, len ? len : 1, 0x3000, PAGE_READWRITE);
    if (!page) return 0;
    copy_bytes(page, input, len);
    apply_rules(page, len);
    int ok = contains_text(page, len, expected);
    if (forbidden) ok = ok && !contains_text(page, len, forbidden);
    VirtualFree(page, 0, 0x8000);
    return ok;
}

int main(void) {
    g_self_module = GetModuleHandleW(0);

    unsigned char* page = 0;
    DWORD total = 0;
    if (!read_page_file(&page, &total)) return 2;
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

    return 0;
}
