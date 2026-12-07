// Small Win32 helpers and the shared log file.
#pragma once
#include <windows.h>

// Append a NUL-terminated string to `out` and return the new end.
char* append_str(char* out, const char* text);

// Append a 64-bit value as lowercase hex, no zero padding.
char* append_hex(char* out, ULONGLONG value);

// Append a 64-bit value as decimal.
char* append_dec(char* out, ULONGLONG value);

// Where the file name starts in a module path, i.e. the end of its directory.
// Callers append there to turn "C:\game\foo.exe" into a sibling path.
WCHAR* dll_dir_end(WCHAR* module_path);

// Write an ASCII string as wide chars at `out` and terminate it; returns the
// new end so callers can chain appends.
WCHAR* append_wide_ascii(WCHAR* out, const char* text);

// Case-insensitive substring test over two narrow strings.
int str_contains_ci(const char* haystack, const char* needle);

// Narrow a wide path (non-ASCII becomes '?') and substring-test it.
int wstr_contains_ci(const WCHAR* wide, const char* needle);

// FNV-1a 64-bit hash of a page, used to name dumps and correlate log lines.
unsigned long long fnv1a64(const void* data, unsigned int len);

// First occurrence of `needle` in `haystack`, or null. Naive scan is fine:
// rules are few and pages are small.
unsigned char* find_bytes(const unsigned char* haystack, unsigned int haystack_len,
                          const unsigned char* needle, unsigned int needle_len);

// Open dinput8_log.txt next to the given module, truncating any previous file,
// and start the writer thread that drains the async log and dump queues.
void log_open_next_to_module(HMODULE module);

// Queue one prebuilt log line. A worker thread performs the disk write; callers
// never block on it. The line is dropped if the queue is full.
void write_log(const char* buf, DWORD len);

// Queue a private copy of `data` for `path`. The worker creates the parent
// directories and writes the file. Returns 0 if the copy could not be queued.
int queue_file_write(const WCHAR* path, const unsigned char* data, unsigned int len);

// Switch write_log to synchronous writes. Call on process termination only:
// the writer thread is already dead and the queue lock may never be released.
void log_begin_process_exit(void);

// Wait for queued log lines and file writes, up to timeout_ms.
void log_flush(DWORD timeout_ms);

// Append a message plus CRLF as one log line.
void log_line(const char* message);
