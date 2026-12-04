#include "../src/dinput8_proxy.c"

void __main(void) {}

// Reads a synthetic page and applies rules/*.rule.
// Run by tools/test_c_rule.sh after every build.
int main(void) {
    g_self_module = GetModuleHandleW(0);

    HANDLE f = CreateFileW(L"page.json", GENERIC_READ, FILE_SHARE_READ, 0, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, 0);
    if (!f || f == INVALID_HANDLE_VALUE) return 2;
    unsigned char* page = (unsigned char*)VirtualAlloc(0, 1 << 20, 0x3000, PAGE_READWRITE);
    if (!page) return 3;
    DWORD got = 0, total = 0;
    while (ReadFile(f, page + total, (1 << 20) - total, &got, 0) && got) total += got;
    CloseHandle(f);
    if (!total) return 4;

    apply_rules(page, total);
    int ok = contains_text(page, total, "PATCH") && !contains_text(page, total, "TOKEN");
    return ok ? 0 : 1;
}
