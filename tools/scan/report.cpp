#include "report.h"

#include "pe_file.h"

#include <cstdio>
#include <cstring>

#ifndef APP_VERSION
#define APP_VERSION "dev"
#endif

namespace scan {
namespace {

constexpr size_t kMaxReportBytes = 256 * 1024;

std::string hex_u32(uint32_t value) {
    char buf[16];
    std::snprintf(buf, sizeof(buf), "0x%x", value);
    return buf;
}

std::string hex_u64(uint64_t value) {
    char buf[24];
    std::snprintf(buf, sizeof(buf), "0x%llx", static_cast<unsigned long long>(value));
    return buf;
}

std::string number(size_t value) {
    return std::to_string(value);
}

std::string flag_string(uint32_t characteristics) {
    std::string out;
    if (characteristics & 0x20000000u) out += "x";
    if (characteristics & 0x40000000u) out += "r";
    if (characteristics & 0x80000000u) out += "w";
    if (out.empty()) out = "-";
    return out;
}

const char* yes_no(bool value) {
    return value ? "yes" : "no";
}

void append_candidate(std::string& out, const char* kind, const Candidate& c) {
    out += kind;
    out += " rva=";
    out += hex_u32(c.rva);
    out += " section=";
    out += c.section.empty() ? "?" : c.section;
    out += " window_rva=";
    out += hex_u32(c.window_rva);
    out += " window=";
    out += c.window.empty() ? "-" : c.window;
    out += '\n';
}

void append_site(std::string& out, const SiteReport& site) {
    out += "site ";
    out += site.name;
    out += " hook_offset=";
    out += std::to_string(site.hook_offset);
    out += " pattern=\"";
    out += site.pattern;
    out += "\" matches=";
    out += number(site.match_count);
    if (site.capped) out += " capped=yes";
    out += '\n';
    if (!site.error.empty()) {
        out += "site_error ";
        out += site.error;
        out += '\n';
        return;
    }
    for (const Candidate& c : site.matches) append_candidate(out, "match", c);
    for (const AnchorReport& anchor : site.anchors) {
        out += "anchor run=\"";
        out += anchor.run;
        out += "\" len=";
        out += number(anchor.length);
        out += " matches=";
        out += number(anchor.match_count);
        if (anchor.capped) out += " capped=yes";
        out += '\n';
        for (const Candidate& c : anchor.candidates) append_candidate(out, "candidate", c);
    }
}

void append_exe(std::string& out, const ExeReport& exe) {
    out += "---\n";
    out += "exe ";
    out += exe.relative_path.empty() ? exe.basename : exe.relative_path;
    out += '\n';
    out += "verdict ";
    out += exe.verdict;
    out += '\n';
    out += "size ";
    out += std::to_string(exe.size);
    out += '\n';
    if (!exe.error.empty()) {
        out += "error ";
        out += exe.error;
        out += '\n';
    }
    if (!exe.pe_ok) return;

    out += "sha256 ";
    out += exe.sha256.empty() ? "unavailable" : exe.sha256;
    out += '\n';
    out += "pe machine=";
    {
        std::string name = machine_name(exe.machine);
        out += name == "unknown" ? hex_u32(exe.machine) : name;
    }
    out += " bits=";
    out += exe.pe32_plus ? "64" : "32";
    out += " timestamp=";
    out += hex_u32(exe.timestamp);
    out += " checksum=";
    out += hex_u32(exe.checksum);
    out += " entry=";
    out += hex_u32(exe.entry_point);
    out += " imagebase=";
    out += hex_u64(exe.image_base);
    out += " sizeofimage=";
    out += hex_u32(exe.size_of_image);
    out += '\n';
    if (!exe.file_version.empty() || !exe.product_version.empty() ||
        !exe.original_filename.empty()) {
        out += "version file=\"";
        out += exe.file_version;
        out += "\" product=\"";
        out += exe.product_version;
        out += "\" original=\"";
        out += exe.original_filename;
        out += "\"\n";
    }

    // Skip the full section/site detail for unrelated executables; the report
    // is meant to be pasted into a forum post.
    if (exe.verdict == "OTHER") return;

    out += "sections ";
    out += number(exe.sections.size());
    out += '\n';
    for (const SectionReport& section : exe.sections) {
        out += "section ";
        out += section.name;
        out += " rva=";
        out += hex_u32(section.rva);
        out += " vsize=";
        out += hex_u32(section.virtual_size);
        out += " raw=";
        out += hex_u32(section.raw_size);
        out += " flags=";
        out += hex_u32(section.characteristics);
        out += " access=";
        out += flag_string(section.characteristics);
        out += " entropy=";
        char ent[16];
        std::snprintf(ent, sizeof(ent), "%.2f", section.entropy);
        out += ent;
        if (section.entropy_sampled) out += "(sample)";
        out += '\n';
    }

    if (!exe.hints.empty()) {
        out += "hints";
        for (const auto& [name, count] : exe.hints) {
            out += ' ';
            out += name;
            out += '=';
            out += number(count);
        }
        out += '\n';
    }

    for (const SiteReport& site : exe.sites) append_site(out, site);
}

} // namespace

std::string render_report(const std::vector<ExeReport>& exes, const std::string& root_name,
                          const std::string& generated, const std::string& tool_version) {
    std::string out;
    out.reserve(4096);

    out += "rlr_scan ";
    out += tool_version.empty() ? APP_VERSION : tool_version;
    out += "\nformat 1\n";
    out += "generated ";
    out += generated.empty() ? "-" : generated;
    out += "\nroot ";
    out += root_name.empty() ? "." : root_name;
    out += "\nexes ";
    out += number(exes.size());
    out += '\n';

    const ExeReport* likely = nullptr;
    for (const ExeReport& exe : exes) {
        if (exe.verdict == "GAME") {
            likely = &exe;
            break;
        }
        if (!likely && exe.verdict == "GAME-CANDIDATE") likely = &exe;
    }
    out += "likely ";
    if (likely) {
        out += likely->relative_path.empty() ? likely->basename : likely->relative_path;
    } else {
        out += "none";
    }
    out += '\n';

    for (const ExeReport& exe : exes) append_exe(out, exe);
    out += "---\nend\n";

    if (out.size() > kMaxReportBytes) {
        size_t cut = out.rfind('\n', kMaxReportBytes);
        if (cut == std::string::npos) cut = kMaxReportBytes;
        out.resize(cut + 1);
        out += "truncated report at 256 KiB\nend\n";
    }
    return out;
}

} // namespace scan
