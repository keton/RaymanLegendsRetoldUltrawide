#include "utils.h"
#include <string.h>

static HANDLE g_log_file;
static volatile long g_log_lock;   // spinlock around WriteFile

char* append_str(char* out, const char* text) { while (*text) *out++ = *text++; return out; }

char* append_hex(char* out, ULONGLONG value) {
    char digits[17]; int len = 0;
    if (!value) { *out++ = '0'; return out; }
    while (value) { unsigned d = (unsigned)(value & 15); digits[len++] = (char)(d < 10 ? '0' + d : 'a' + d - 10); value >>= 4; }
    while (len) *out++ = digits[--len];
    return out;
}

char* append_dec(char* out, ULONGLONG value) {
    char digits[24]; int len = 0;
    if (!value) { *out++ = '0'; return out; }
    while (value) { digits[len++] = (char)('0' + (value % 10)); value /= 10; }
    while (len) *out++ = digits[--len];
    return out;
}

WCHAR* dll_dir_end(WCHAR* module_path) {
    WCHAR* end = module_path + wcslen(module_path);
    while (end > module_path && end[-1] != '\\' && end[-1] != '/') end--;
    return end;
}

WCHAR* append_wide_ascii(WCHAR* out, const char* text) {
    for (int i = 0; text[i]; i++) *out++ = (WCHAR)text[i];
    *out = 0;
    return out;
}

int str_contains_ci(const char* haystack, const char* needle) {
    size_t needle_len = strlen(needle);
    for (; haystack && *haystack; haystack++)
        if (!_strnicmp(haystack, needle, needle_len)) return 1;
    return 0;
}

int wstr_contains_ci(const WCHAR* wide, const char* needle) {
    char narrow[320]; int len = 0;
    while (wide && *wide && len < 310) { WCHAR c = *wide++; narrow[len++] = (c < 128) ? (char)c : '?'; }
    narrow[len] = 0;
    return str_contains_ci(narrow, needle);
}

unsigned long long fnv1a64(const void* data, unsigned int len) {
    const unsigned char* p = (const unsigned char*)data;
    unsigned long long hash = 0xcbf29ce484222325ULL;
    for (unsigned int i = 0; i < len; i++) { hash ^= p[i]; hash *= 0x100000001b3ULL; }
    return hash;
}

unsigned char* find_bytes(const unsigned char* haystack, unsigned int haystack_len,
                          const unsigned char* needle, unsigned int needle_len) {
    if (!needle_len || haystack_len < needle_len) return 0;
    for (unsigned int i = 0; i + needle_len <= haystack_len; i++) {
        if (!memcmp(haystack + i, needle, needle_len)) return (unsigned char*)(haystack + i);
    }
    return 0;
}

void log_open_next_to_module(HMODULE module) {
    WCHAR log_path[300]; DWORD path_len = GetModuleFileNameW(module, log_path, 300);
    if (!path_len || path_len >= 280) return;
    append_wide_ascii(dll_dir_end(log_path), "dinput8_log.txt");
    g_log_file = CreateFileW(log_path, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, 0, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0);
    if (g_log_file == INVALID_HANDLE_VALUE) g_log_file = 0;
}

void write_log(const char* buf, DWORD len) {
    DWORD written;
    while (__atomic_exchange_n(&g_log_lock, 1, __ATOMIC_ACQUIRE)) { }
    if (g_log_file) WriteFile(g_log_file, buf, len, &written, 0);
    __atomic_store_n(&g_log_lock, 0, __ATOMIC_RELEASE);
}

void log_line(const char* message) {
    char line[256]; char* out = line;
    out = append_str(out, message);
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}
