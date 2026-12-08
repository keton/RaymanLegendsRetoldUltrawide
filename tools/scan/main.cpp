// rlr_scan: copy next to the game .exe, run, send back rlr_scan_report.txt.
#include "scan.h"

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <shellapi.h>

#include <cstdio>
#include <cwchar>
#include <iterator>
#include <string>
#include <vector>

#ifndef APP_VERSION
#define APP_VERSION "dev"
#endif

namespace {

std::wstring environment(const wchar_t* name) {
    wchar_t buffer[32768];
    DWORD length = GetEnvironmentVariableW(name, buffer, static_cast<DWORD>(std::size(buffer)));
    if (!length || length >= std::size(buffer)) return {};
    return std::wstring(buffer, length);
}

std::wstring local_time_text() {
    SYSTEMTIME time{};
    GetLocalTime(&time);
    wchar_t text[64];
    std::swprintf(text, std::size(text), L"%04u-%02u-%02uT%02u:%02u:%02u",
                  time.wYear, time.wMonth, time.wDay, time.wHour, time.wMinute, time.wSecond);
    return text;
}

void print_utf8(const std::string& text) {
    std::fwrite(text.data(), 1, text.size(), stdout);
}

void print_wide(const std::wstring& text) {
    std::string utf8 = scan::to_utf8(text);
    print_utf8(utf8);
}

bool write_with_fallback(const std::wstring& requested, bool allow_fallback,
                         const std::string& report, std::wstring& written, std::string& error) {
    if (scan::write_text_file(requested, report, error)) {
        written = requested;
        return true;
    }
    if (!allow_fallback) return false;

    const wchar_t* homes[] = {L"USERPROFILE", L"TEMP"};
    const wchar_t* names[] = {L"rlr_scan_report.txt", L"rlr_scan_report.txt"};
    for (int i = 0; i < 2; i++) {
        std::wstring base = environment(homes[i]);
        if (base.empty()) continue;
        std::wstring candidate = (i == 0) ? scan::join_path(scan::join_path(base, L"Desktop"),
                                                            names[i])
                                          : scan::join_path(base, names[i]);
        if (scan::write_text_file(candidate, report, error)) {
            written = candidate;
            return true;
        }
    }
    return false;
}

} // namespace

int main() {
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv) {
        std::printf("rlr_scan: cannot read command line\n");
        return 2;
    }

    bool no_args = argc <= 1;
    std::wstring target;
    std::wstring output;
    bool explicit_output = false;
    for (int i = 1; i < argc; i++) {
        std::wstring arg = argv[i];
        if (arg == L"--out") {
            if (i + 1 >= argc) {
                std::printf("usage: rlr_scan [folder-or-exe] [--out report.txt]\n");
                LocalFree(argv);
                return 2;
            }
            output = argv[++i];
            explicit_output = true;
        } else if (target.empty()) {
            target = arg;
        } else {
            std::printf("usage: rlr_scan [folder-or-exe] [--out report.txt]\n");
            LocalFree(argv);
            return 2;
        }
    }

    std::wstring scanner_dir = scan::module_dir();
    if (target.empty()) target = scanner_dir;
    if (output.empty()) output = scan::join_path(scanner_dir, L"rlr_scan_report.txt");

    DWORD attributes = GetFileAttributesW(target.c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES) {
        std::printf("rlr_scan: path not found: ");
        print_wide(target);
        std::printf("\n");
        LocalFree(argv);
        return 2;
    }
    bool target_is_dir = (attributes & FILE_ATTRIBUTE_DIRECTORY) != 0;
    std::wstring root = target_is_dir ? target : scan::parent_dir(target);
    std::wstring root_name = scan::file_name(root);

    std::printf("rlr_scan %s\n", APP_VERSION);
    std::printf("scanning ");
    print_wide(target_is_dir ? target : scan::parent_dir(target));
    std::printf(" ...\n");

    std::wstring scanner_path;
    {
        wchar_t path[32768];
        DWORD length = GetModuleFileNameW(nullptr, path, static_cast<DWORD>(std::size(path)));
        if (length && length < std::size(path)) scanner_path.assign(path, length);
    }
    std::vector<scan::ExeReport> reports = scan::scan_target(target, scanner_path);

    std::string report = scan::render_report(reports, scan::to_utf8(root_name),
                                             scan::to_utf8(local_time_text()), APP_VERSION);
    std::wstring written;
    std::string error;
    if (!write_with_fallback(output, !explicit_output, report, written, error)) {
        std::printf("rlr_scan: cannot write report: %s\n", error.c_str());
        LocalFree(argv);
        return 2;
    }

    std::printf("executables scanned: %zu\n", reports.size());
    for (const scan::ExeReport& exe : reports) {
        std::printf("  %-14s %s\n", exe.verdict.c_str(),
                    exe.relative_path.empty() ? exe.basename.c_str() : exe.relative_path.c_str());
    }
    std::printf("report: ");
    print_wide(written);
    std::printf("\n");
    if (reports.empty()) std::printf("no .exe files found; send the report anyway\n");

    LocalFree(argv);
    if (no_args) {
        std::printf("Press Enter to exit...");
        std::fflush(stdout);
        std::getchar();
    }
    return 0;
}
