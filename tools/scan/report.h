// Plain-text report model for the scanner. Rendering is deliberately separate
// from PE parsing and Windows metadata so it can be tested without a game exe.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

namespace scan {

struct Candidate {
    uint32_t rva = 0;
    uint32_t window_rva = 0;
    std::string section;
    std::string window; // space-separated hex
};

struct AnchorReport {
    std::string run;
    size_t length = 0;
    size_t match_count = 0;
    bool capped = false;
    std::vector<Candidate> candidates;
};

struct SiteReport {
    std::string name;
    std::string pattern;
    unsigned hook_offset = 0;
    size_t match_count = 0;
    bool capped = false;
    std::vector<Candidate> matches;
    std::vector<AnchorReport> anchors;
    std::string error;
};

struct SectionReport {
    std::string name;
    uint32_t rva = 0;
    uint32_t virtual_size = 0;
    uint32_t raw_size = 0;
    uint32_t characteristics = 0;
    double entropy = 0.0;
    bool entropy_sampled = false;
};

struct ExeReport {
    std::string relative_path;
    std::string basename;
    std::string verdict = "OTHER";
    bool pe_ok = false;
    std::string error;
    uint64_t size = 0;
    std::string sha256;
    uint16_t machine = 0;
    bool pe32_plus = false;
    uint32_t timestamp = 0;
    uint32_t checksum = 0;
    uint32_t entry_point = 0;
    uint32_t size_of_image = 0;
    uint64_t image_base = 0;
    std::string file_version;
    std::string product_version;
    std::string original_filename;
    std::vector<SectionReport> sections;
    std::vector<std::pair<std::string, size_t>> hints;
    std::vector<SiteReport> sites;
};

std::string render_report(const std::vector<ExeReport>& exes, const std::string& root_name,
                          const std::string& generated, const std::string& tool_version);

} // namespace scan
