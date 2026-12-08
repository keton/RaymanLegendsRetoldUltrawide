#include "scan.h"

#include "pattern_sites.h"
#include "patterns.h"
#include "pe_file.h"

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <bcrypt.h>
#include <winver.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <iterator>
#include <vector>

namespace scan {
namespace {

constexpr size_t kMaxSiteMatches = 16;
constexpr size_t kMaxAnchorMatches = 64;
constexpr size_t kMaxAnchorWindows = 8;
constexpr size_t kMaxAnchorNoise = 32;
constexpr size_t kAnchorMinLength = 6;
constexpr size_t kMaxAnchorRuns = 4;
constexpr size_t kWindowRadius = 16;
constexpr size_t kEntropySample = 4 * 1024 * 1024;
constexpr uint64_t kCandidateMinSize = 10ull * 1024 * 1024;

struct MappedFile {
    HANDLE file = INVALID_HANDLE_VALUE;
    HANDLE mapping = nullptr;
    const uint8_t* data = nullptr;
    size_t size = 0;

    ~MappedFile() {
        if (data) UnmapViewOfFile(data);
        if (mapping) CloseHandle(mapping);
        if (file != INVALID_HANDLE_VALUE) CloseHandle(file);
    }

    bool open(const std::wstring& path, std::string& error) {
        file = CreateFileW(path.c_str(), GENERIC_READ,
                           FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                           OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE) {
            error = "open failed";
            return false;
        }
        LARGE_INTEGER length{};
        if (!GetFileSizeEx(file, &length)) {
            error = "size query failed";
            return false;
        }
        if (length.QuadPart <= 0) {
            error = "empty file";
            return false;
        }
        if (static_cast<uint64_t>(length.QuadPart) > static_cast<uint64_t>(SIZE_MAX)) {
            error = "file too large";
            return false;
        }
        size = static_cast<size_t>(length.QuadPart);
        mapping = CreateFileMappingW(file, nullptr, PAGE_READONLY, 0, 0, nullptr);
        if (!mapping) {
            error = "mapping failed";
            return false;
        }
        data = static_cast<const uint8_t*>(MapViewOfFile(mapping, FILE_MAP_READ, 0, 0, 0));
        if (!data) {
            error = "map view failed";
            return false;
        }
        return true;
    }
};

std::string lower_ascii(std::string text) {
    for (char& c : text) {
        if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    }
    return text;
}

std::string hex_digest(const uint8_t* digest, size_t size) {
    static const char digits[] = "0123456789abcdef";
    std::string out;
    out.reserve(size * 2);
    for (size_t i = 0; i < size; i++) {
        out.push_back(digits[digest[i] >> 4]);
        out.push_back(digits[digest[i] & 0xf]);
    }
    return out;
}

std::string sha256(const uint8_t* data, size_t size) {
    BCRYPT_ALG_HANDLE algorithm = nullptr;
    BCRYPT_HASH_HANDLE hash = nullptr;
    DWORD object_size = 0;
    DWORD written = 0;
    std::vector<uint8_t> object;
    uint8_t digest[32];
    std::string result;

    if (!BCRYPT_SUCCESS(BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, nullptr, 0)))
        return result;
    if (!BCRYPT_SUCCESS(BCryptGetProperty(algorithm, BCRYPT_OBJECT_LENGTH,
                                          reinterpret_cast<PUCHAR>(&object_size), sizeof(object_size),
                                          &written, 0)))
        goto done;
    object.resize(object_size);
    if (!BCRYPT_SUCCESS(BCryptCreateHash(algorithm, &hash, object.data(), object_size, nullptr, 0, 0)))
        goto done;
    for (size_t offset = 0; offset < size;) {
        size_t chunk = std::min<size_t>(size - offset, 1u << 20);
        if (!BCRYPT_SUCCESS(BCryptHashData(hash, const_cast<PUCHAR>(data + offset),
                                           static_cast<ULONG>(chunk), 0)))
            goto done;
        offset += chunk;
    }
    if (!BCRYPT_SUCCESS(BCryptFinishHash(hash, digest, sizeof(digest), 0))) goto done;
    result = hex_digest(digest, sizeof(digest));

done:
    if (hash) BCryptDestroyHash(hash);
    if (algorithm) BCryptCloseAlgorithmProvider(algorithm, 0);
    return result;
}

double entropy_of(const uint8_t* data, size_t length, bool& sampled) {
    sampled = length > kEntropySample;
    if (sampled) length = kEntropySample;
    if (!data || length == 0) return 0.0;
    size_t counts[256] = {};
    for (size_t i = 0; i < length; i++) counts[data[i]]++;
    double result = 0.0;
    for (size_t count : counts) {
        if (!count) continue;
        double p = static_cast<double>(count) / static_cast<double>(length);
        result -= p * std::log2(p);
    }
    return result;
}

size_t count_needle(const uint8_t* data, size_t size, const char* needle, size_t cap) {
    size_t n = std::strlen(needle);
    if (!data || n == 0 || n > size) return 0;
    size_t count = 0;
    const uint8_t* cursor = data;
    const uint8_t* end = data + size;
    while (count < cap) {
        const uint8_t* hit = static_cast<const uint8_t*>(
            std::memchr(cursor, needle[0], static_cast<size_t>(end - cursor)));
        if (!hit || static_cast<size_t>(end - hit) < n) break;
        if (std::memcmp(hit, needle, n) == 0) count++;
        cursor = hit + 1;
    }
    return count;
}

std::wstring query_version_string(void* info, WORD language, WORD code_page, const wchar_t* name) {
    wchar_t key[128];
    std::swprintf(key, sizeof(key) / sizeof(key[0]),
                  L"\\StringFileInfo\\%04x%04x\\%ls", language, code_page, name);
    wchar_t* value = nullptr;
    UINT length = 0;
    if (!VerQueryValueW(info, key, reinterpret_cast<LPVOID*>(&value), &length) || !value)
        return {};
    while (length && value[length - 1] == 0) length--;
    return std::wstring(value, value + length);
}

void read_version_info(const std::wstring& path, ExeReport& report) {
    DWORD unused = 0;
    DWORD size = GetFileVersionInfoSizeW(path.c_str(), &unused);
    if (!size) return;
    std::vector<uint8_t> buffer(size);
    if (!GetFileVersionInfoW(path.c_str(), 0, size, buffer.data())) return;

    VS_FIXEDFILEINFO* fixed = nullptr;
    UINT fixed_length = 0;
    if (VerQueryValueW(buffer.data(), L"\\", reinterpret_cast<LPVOID*>(&fixed),
                       &fixed_length) &&
        fixed && fixed_length >= sizeof(VS_FIXEDFILEINFO) &&
        fixed->dwSignature == 0xFEEF04BD) {
        wchar_t text[64];
        std::swprintf(text, sizeof(text) / sizeof(text[0]), L"%u.%u.%u.%u",
                      HIWORD(fixed->dwFileVersionMS), LOWORD(fixed->dwFileVersionMS),
                      HIWORD(fixed->dwFileVersionLS), LOWORD(fixed->dwFileVersionLS));
        report.file_version = to_utf8(text);
    }

    struct Translation {
        WORD language;
        WORD code_page;
    };
    Translation* translations = nullptr;
    UINT translation_length = 0;
    WORD language = 0x0409;
    WORD code_page = 0x04b0;
    if (VerQueryValueW(buffer.data(), L"\\VarFileInfo\\Translation",
                       reinterpret_cast<LPVOID*>(&translations), &translation_length) &&
        translations && translation_length >= sizeof(Translation)) {
        language = translations[0].language;
        code_page = translations[0].code_page;
    }
    report.product_version =
        to_utf8(query_version_string(buffer.data(), language, code_page, L"ProductVersion"));
    if (report.product_version.empty()) {
        report.product_version =
            to_utf8(query_version_string(buffer.data(), language, code_page, L"ProductName"));
    }
    if (report.product_version.empty()) {
        report.product_version =
            to_utf8(query_version_string(buffer.data(), language, code_page, L"FileDescription"));
    }
    report.original_filename =
        to_utf8(query_version_string(buffer.data(), language, code_page, L"OriginalFilename"));
}

Candidate make_candidate(const Section& section, const uint8_t* data, size_t length,
                         size_t offset, size_t match_length) {
    Candidate candidate;
    candidate.rva = section.virtual_address + static_cast<uint32_t>(offset);
    candidate.section = section.name;
    size_t start = offset > kWindowRadius ? offset - kWindowRadius : 0;
    size_t end = std::min(length, offset + match_length + kWindowRadius);
    candidate.window_rva = section.virtual_address + static_cast<uint32_t>(start);
    candidate.window = hex_bytes(data + start, end - start);
    return candidate;
}

struct SiteDef {
    const char* name;
    const char* pattern;
    unsigned hook_offset;
};

std::vector<SiteDef> site_defs() {
    std::vector<SiteDef> defs;
    for (const PatternSite& site : aspect_sites)
        defs.push_back({site.name, site.pattern, site.hook_offset});
    defs.push_back({"zstd", zstd_signature, 0});
    return defs;
}

bool candidate_seen(const std::vector<Candidate>& candidates, uint32_t rva) {
    for (const Candidate& c : candidates) {
        if (c.rva == rva) return true;
    }
    return false;
}

void scan_site(const uint8_t* file, size_t size, const PeInfo& pe, const SiteDef& def,
               SiteReport& out) {
    out.name = def.name;
    out.pattern = def.pattern;
    out.hook_offset = def.hook_offset;

    Pattern pattern;
    if (!pattern.parse(def.pattern)) {
        out.error = "invalid pattern";
        return;
    }

    std::vector<const Section*> sections;
    for (const Section& section : pe.sections) {
        if (section.executable()) sections.push_back(&section);
    }
    if (sections.empty()) {
        for (const Section& section : pe.sections) sections.push_back(&section);
    }

    for (const Section* section : sections) {
        size_t length = 0;
        const uint8_t* data = section_data(file, size, *section, length);
        if (!data) continue;
        std::vector<size_t> offsets;
        bool capped = false;
        size_t found = find_matches(data, length, pattern, kMaxSiteMatches, offsets, &capped);
        out.match_count += found;
        if (capped) out.capped = true;
        for (size_t offset : offsets) {
            uint32_t rva = section->virtual_address + static_cast<uint32_t>(offset);
            if (candidate_seen(out.matches, rva)) continue;
            out.matches.push_back(make_candidate(*section, data, length, offset,
                                                 pattern.bytes.size()));
        }
    }
    if (out.match_count > 0) return;
    if (std::find(pattern.mask.begin(), pattern.mask.end(), 0) == pattern.mask.end()) return;

    std::vector<Anchor> anchors = make_anchors(pattern, kAnchorMinLength);
    if (static_cast<size_t>(std::count_if(anchors.begin(), anchors.end(), [](const Anchor& a) {
            return a.length >= kAnchorMinLength;
        })) == 0) {
        return;
    }

    size_t runs = 0;
    for (const Anchor& anchor : anchors) {
        if (runs++ >= kMaxAnchorRuns) break;
        Pattern run_pattern;
        if (!run_pattern.parse(anchor.run)) continue;
        AnchorReport anchor_report;
        anchor_report.run = anchor.run;
        anchor_report.length = anchor.length;

        for (const Section* section : sections) {
            size_t length = 0;
            const uint8_t* data = section_data(file, size, *section, length);
            if (!data) continue;
            std::vector<size_t> offsets;
            bool capped = false;
            size_t found = find_matches(data, length, run_pattern, kMaxAnchorMatches, offsets,
                                        &capped);
            anchor_report.match_count += found;
            if (capped) anchor_report.capped = true;
            // Generic runs produce noise; report the count but no windows.
            if (anchor_report.match_count > kMaxAnchorNoise) continue;
            for (size_t offset : offsets) {
                if (anchor_report.candidates.size() >= kMaxAnchorWindows) break;
                uint32_t rva = section->virtual_address + static_cast<uint32_t>(offset);
                if (candidate_seen(out.matches, rva)) continue;
                if (candidate_seen(anchor_report.candidates, rva)) continue;
                anchor_report.candidates.push_back(make_candidate(*section, data, length, offset,
                                                                  run_pattern.bytes.size()));
            }
        }
        if (anchor_report.match_count > kMaxAnchorNoise) {
            anchor_report.candidates.clear();
            anchor_report.capped = true;
        }
        out.anchors.push_back(std::move(anchor_report));
    }
}

bool has_section(const PeInfo& pe, const char* name) {
    for (const Section& section : pe.sections) {
        if (section.name == name) return true;
    }
    return false;
}

std::string verdict_for(const ExeReport& exe, const PeInfo& pe) {
    bool matched = false;
    for (const SiteReport& site : exe.sites) {
        if (site.match_count > 0) matched = true;
    }
    if (matched) return "GAME";

    bool layout = false;
    static const char* names[] = {".data1", ".srdata", ".UBX0", ".UBX1",
                                  ".UBX2",  ".UBX3",   ".UBX4",  ".xtext"};
    for (const char* name : names) {
        if (has_section(pe, name)) {
            layout = true;
            break;
        }
    }
    std::string product = lower_ascii(exe.product_version);
    std::string original = lower_ascii(exe.original_filename);
    bool rayman = product.find("rayman") != std::string::npos ||
                  original.find("rayman") != std::string::npos;
    for (const auto& [name, count] : exe.hints) {
        if (count && (name == "Snowdrop" || name == "Rayman Legends" ||
                      name == "RaymanLegendsRetold"))
            rayman = true;
    }
    if (exe.pe32_plus && exe.size >= kCandidateMinSize && (layout || rayman))
        return "GAME-CANDIDATE";
    return "OTHER";
}

void scan_exe(const std::wstring& path, const std::wstring& relative, ExeReport& out) {
    out.relative_path = to_utf8(relative);
    std::replace(out.relative_path.begin(), out.relative_path.end(), '\\', '/');
    out.basename = to_utf8(file_name(path));

    MappedFile file;
    std::string error;
    if (!file.open(path, error)) {
        out.error = error;
        return;
    }
    out.size = file.size;
    out.sha256 = sha256(file.data, file.size);

    PeInfo pe;
    if (!parse_pe(file.data, file.size, pe)) {
        out.error = pe.error;
        return;
    }
    out.pe_ok = true;
    out.machine = pe.machine;
    out.pe32_plus = pe.pe32_plus;
    out.timestamp = pe.timestamp;
    out.checksum = pe.checksum;
    out.entry_point = pe.entry_point;
    out.size_of_image = pe.size_of_image;
    out.image_base = pe.image_base;

    read_version_info(path, out);

    for (const Section& section : pe.sections) {
        SectionReport report;
        report.name = section.name;
        report.rva = section.virtual_address;
        report.virtual_size = section.virtual_size;
        report.raw_size = section.raw_size;
        report.characteristics = section.characteristics;
        size_t length = 0;
        const uint8_t* data = section_data(file.data, file.size, section, length);
        report.entropy = entropy_of(data, length, report.entropy_sampled);
        out.sections.push_back(std::move(report));
    }

    static const char* hints[] = {"Snowdrop", "Rayman Legends", "RaymanLegendsRetold",
                                  "UPC_", "UbisoftConnect", "Steam64", "uplay"};
    for (const char* hint : hints) {
        out.hints.emplace_back(hint, count_needle(file.data, file.size, hint, 100000));
    }

    for (const SiteDef& def : site_defs()) {
        SiteReport report;
        scan_site(file.data, file.size, pe, def, report);
        out.sites.push_back(std::move(report));
    }

    out.verdict = verdict_for(out, pe);
}

std::wstring trim_separators(std::wstring path) {
    while (path.size() > 1 && (path.back() == L'\\' || path.back() == L'/')) path.pop_back();
    return path;
}

bool same_file_name(const std::wstring& a, const std::wstring& b) {
    return _wcsicmp(file_name(a).c_str(), file_name(b).c_str()) == 0;
}

void collect_exes(const std::wstring& dir, int depth, const std::wstring& self_path,
                  std::vector<std::wstring>& out) {
    WIN32_FIND_DATAW data{};
    std::wstring pattern = join_path(dir, L"*");
    HANDLE find = FindFirstFileW(pattern.c_str(), &data);
    if (find == INVALID_HANDLE_VALUE) return;
    do {
        if (std::wcscmp(data.cFileName, L".") == 0 || std::wcscmp(data.cFileName, L"..") == 0)
            continue;
        std::wstring full = join_path(dir, data.cFileName);
        if (data.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
            if (depth > 0 && !(data.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT))
                collect_exes(full, depth - 1, self_path, out);
            continue;
        }
        size_t length = std::wcslen(data.cFileName);
        if (length < 4 || _wcsicmp(data.cFileName + length - 4, L".exe") != 0) continue;
        if (!self_path.empty() && same_file_name(full, self_path)) continue;
        out.push_back(full);
    } while (FindNextFileW(find, &data));
    FindClose(find);
}

std::wstring relative_to(const std::wstring& root, const std::wstring& path) {
    if (path.size() > root.size() && _wcsnicmp(path.c_str(), root.c_str(), root.size()) == 0 &&
        (path[root.size()] == L'\\' || path[root.size()] == L'/')) {
        return path.substr(root.size() + 1);
    }
    return file_name(path);
}

} // namespace

std::vector<ExeReport> scan_target(const std::wstring& target, const std::wstring& self_path) {
    std::vector<ExeReport> reports;
    std::wstring clean = trim_separators(target);
    DWORD attributes = GetFileAttributesW(clean.c_str());
    if (attributes == INVALID_FILE_ATTRIBUTES) return reports;

    if (attributes & FILE_ATTRIBUTE_DIRECTORY) {
        std::vector<std::wstring> files;
        collect_exes(clean, 2, self_path, files);
        std::sort(files.begin(), files.end());
        for (const std::wstring& file : files) {
            ExeReport report;
            scan_exe(file, relative_to(clean, file), report);
            reports.push_back(std::move(report));
        }
    } else {
        ExeReport report;
        scan_exe(clean, file_name(clean), report);
        reports.push_back(std::move(report));
    }
    return reports;
}

std::wstring module_dir() {
    wchar_t path[32768];
    DWORD length = GetModuleFileNameW(nullptr, path, static_cast<DWORD>(std::size(path)));
    if (!length || length >= std::size(path)) return L".";
    return parent_dir(std::wstring(path, length));
}

std::wstring file_name(const std::wstring& path) {
    size_t pos = path.find_last_of(L"\\/");
    if (pos == std::wstring::npos) return path;
    return path.substr(pos + 1);
}

std::wstring parent_dir(const std::wstring& path) {
    std::wstring clean = trim_separators(path);
    size_t pos = clean.find_last_of(L"\\/");
    if (pos == std::wstring::npos) return L".";
    if (pos == 0) return clean.substr(0, 1);
    return clean.substr(0, pos);
}

std::wstring join_path(const std::wstring& dir, const std::wstring& name) {
    if (dir.empty()) return name;
    wchar_t last = dir.back();
    if (last == L'\\' || last == L'/') return dir + name;
    return dir + L"\\" + name;
}

std::string to_utf8(const std::wstring& text) {
    if (text.empty()) return {};
    int bytes = WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()),
                                    nullptr, 0, nullptr, nullptr);
    if (bytes <= 0) return {};
    std::string out(static_cast<size_t>(bytes), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.data(), static_cast<int>(text.size()), out.data(), bytes,
                        nullptr, nullptr);
    return out;
}

bool write_text_file(const std::wstring& path, const std::string& text, std::string& error) {
    HANDLE file = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                              FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) {
        error = "cannot create report";
        return false;
    }
    size_t offset = 0;
    while (offset < text.size()) {
        DWORD chunk = static_cast<DWORD>(std::min<size_t>(text.size() - offset, 1u << 20));
        DWORD written = 0;
        if (!WriteFile(file, text.data() + offset, chunk, &written, nullptr) ||
            written != chunk) {
            CloseHandle(file);
            error = "write failed";
            return false;
        }
        offset += written;
    }
    CloseHandle(file);
    return true;
}

} // namespace scan
