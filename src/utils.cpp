#include "utils.h"
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

static HANDLE g_log_file;
static volatile long g_queue_lock;

// Log lines are copied into this ring and written by one worker thread. A full
// ring drops the line instead of blocking a game thread.
#define LOG_QUEUE_SIZE 4096
#define LOG_LINE_MAX 320

struct LogLine {
    DWORD len;
    char data[LOG_LINE_MAX];
};

// Page dumps are queued as private copies; the worker owns and frees them.
struct FileJob {
    FileJob* next;
    DWORD len;
    unsigned char* data;
    WCHAR path[300];
};

static LogLine g_log_queue[LOG_QUEUE_SIZE];
static unsigned int g_log_head;
static unsigned int g_log_tail;
static FileJob* g_file_head;
static FileJob* g_file_tail;
static HANDLE g_log_thread;
static HANDLE g_log_event;
static volatile long g_log_pending;
static volatile long g_log_dropped;
static int g_log_direct;          // process exiting: write_log skips the queue

static void lock_queue(void) {
    while (__atomic_exchange_n(&g_queue_lock, 1, __ATOMIC_ACQUIRE)) { }
}

static void unlock_queue(void) {
    __atomic_store_n(&g_queue_lock, 0, __ATOMIC_RELEASE);
}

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

// dumps\json\ may not exist yet. Create the file's directory and its parent,
// which covers the fixed dumps\<subdir>\ layout; deeper paths are not used.
static void create_parent_directories(WCHAR* path) {
    WCHAR* last = wcsrchr(path, L'\\');
    if (!last) return;
    WCHAR saved = *last;
    *last = 0;
    WCHAR* parent = wcsrchr(path, L'\\');
    if (parent) {
        WCHAR saved_parent = *parent;
        *parent = 0;
        CreateDirectoryW(path, 0);
        *parent = saved_parent;
    }
    CreateDirectoryW(path, 0);
    *last = saved;
}

static void write_file_now(const WCHAR* path, const unsigned char* data, DWORD len) {
    WCHAR copy[300];
    wcsncpy(copy, path, 299);
    copy[299] = 0;
    create_parent_directories(copy);
    HANDLE file = CreateFileW(copy, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, 0,
                              CREATE_NEW, FILE_ATTRIBUTE_NORMAL, 0);
    if (!file || file == INVALID_HANDLE_VALUE) return;
    DWORD written = 0;
    WriteFile(file, data, len, &written, 0);
    CloseHandle(file);
}

static void write_log_raw(const char* buf, DWORD len) {
    if (!g_log_file) return;
    DWORD written = 0;
    WriteFile(g_log_file, buf, len, &written, 0);
}

static int pop_log(LogLine* out) {
    lock_queue();
    if (g_log_head == g_log_tail) { unlock_queue(); return 0; }
    *out = g_log_queue[g_log_tail % LOG_QUEUE_SIZE];
    g_log_tail++;
    unlock_queue();
    return 1;
}

static FileJob* pop_file_job(void) {
    lock_queue();
    FileJob* job = g_file_head;
    if (job) {
        g_file_head = job->next;
        if (!g_file_head) g_file_tail = 0;
    }
    unlock_queue();
    return job;
}

// The worker only calls kernel32 file APIs. It cannot start until DllMain
// returns (thread attach is serialized behind the loader lock), so nothing on
// the attach path may wait for it. Log and dump writes happen here, never on a
// game thread while the game runs.
static DWORD WINAPI log_writer_thread(void*) {
    for (;;) {
        WaitForSingleObject(g_log_event, INFINITE);
        for (;;) {
            int did_work = 0;
            FileJob* job = pop_file_job();
            if (job) {
                write_file_now(job->path, job->data, job->len);
                free(job->data);
                free(job);
                __atomic_sub_fetch(&g_log_pending, 1, __ATOMIC_RELAXED);
                did_work = 1;
            }
            LogLine line;
            if (pop_log(&line)) {
                write_log_raw(line.data, line.len);
                __atomic_sub_fetch(&g_log_pending, 1, __ATOMIC_RELAXED);
                did_work = 1;
            }
            if (!did_work) break;
        }
    }
    return 0;
}

void log_open_next_to_module(HMODULE module) {
    WCHAR log_path[300]; DWORD path_len = GetModuleFileNameW(module, log_path, 300);
    if (!path_len || path_len >= 280) return;
    append_wide_ascii(dll_dir_end(log_path), "dinput8_log.txt");
    g_log_file = CreateFileW(log_path, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, 0,
                             CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, 0);
    if (g_log_file == INVALID_HANDLE_VALUE) g_log_file = 0;
    if (!g_log_thread && g_log_file) {
        g_log_event = CreateEventW(0, FALSE, FALSE, 0);
        if (g_log_event) {
            g_log_thread = CreateThread(0, 0, log_writer_thread, 0, 0, 0);
            if (!g_log_thread) {
                CloseHandle(g_log_event);
                g_log_event = 0;
            }
        }
    }
}

// Process termination kills the writer thread before DllMain(detach), which
// may leave g_queue_lock held. The caller guarantees no other thread runs, so
// write straight to the file instead of touching the queue.
void log_begin_process_exit(void) {
    g_log_direct = 1;
}

void write_log(const char* buf, DWORD len) {
    if (!buf || !len || !g_log_file) return;
    if (g_log_direct) {
        write_log_raw(buf, len);
        return;
    }
    if (!g_log_thread) {
        lock_queue();
        write_log_raw(buf, len);
        unlock_queue();
        return;
    }
    if (len > LOG_LINE_MAX) len = LOG_LINE_MAX;
    lock_queue();
    if (g_log_head - g_log_tail >= LOG_QUEUE_SIZE) {
        __atomic_add_fetch(&g_log_dropped, 1, __ATOMIC_RELAXED);
        unlock_queue();
        return;
    }
    LogLine* slot = &g_log_queue[g_log_head % LOG_QUEUE_SIZE];
    slot->len = len;
    memcpy(slot->data, buf, len);
    g_log_head++;
    __atomic_add_fetch(&g_log_pending, 1, __ATOMIC_RELAXED);
    unlock_queue();
    SetEvent(g_log_event);
}

int queue_file_write(const WCHAR* path, const unsigned char* data, unsigned int len) {
    if (!path || !data || !len) return 0;
    if (!g_log_thread) {
        if (!g_log_file) return 0;
        write_file_now(path, data, len);
        return 1;
    }
    FileJob* job = (FileJob*)malloc(sizeof(FileJob));
    if (!job) return 0;
    unsigned char* copy = (unsigned char*)malloc(len);
    if (!copy) { free(job); return 0; }
    memcpy(copy, data, len);
    wcsncpy(job->path, path, 299);
    job->path[299] = 0;
    job->data = copy;
    job->len = len;
    job->next = 0;
    lock_queue();
    if (g_file_tail) g_file_tail->next = job; else g_file_head = job;
    g_file_tail = job;
    __atomic_add_fetch(&g_log_pending, 1, __ATOMIC_RELAXED);
    unlock_queue();
    SetEvent(g_log_event);
    return 1;
}

void log_flush(DWORD timeout_ms) {
    DWORD start = GetTickCount();
    for (;;) {
        // On process exit Windows may terminate the writer before DllMain
        // detach; pending entries can no longer drain, so do not wait for them.
        if (g_log_thread && WaitForSingleObject(g_log_thread, 0) != WAIT_TIMEOUT) return;
        while (__atomic_load_n(&g_log_pending, __ATOMIC_ACQUIRE)) {
            if ((DWORD)(GetTickCount() - start) >= timeout_ms) return;
            Sleep(1);
        }
        long dropped = __atomic_exchange_n(&g_log_dropped, 0, __ATOMIC_ACQ_REL);
        if (!dropped) return;
        char line[80]; char* out = line;
        out = append_str(out, "log: dropped "); out = append_dec(out, (ULONGLONG)dropped);
        out = append_str(out, " lines\r\n");
        write_log(line, (DWORD)(out - line));
    }
}

void log_line(const char* message) {
    char line[256]; char* out = line;
    out = append_str(out, message);
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}
