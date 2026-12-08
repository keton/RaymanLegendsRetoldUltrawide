// Synthetic-PE test for the scanner's parser, matcher and report. No game data.
#include "patterns.h"
#include "pe_file.h"
#include "report.h"

#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

namespace {

void put16(std::vector<uint8_t>& data, size_t offset, uint16_t value) {
    data[offset] = static_cast<uint8_t>(value);
    data[offset + 1] = static_cast<uint8_t>(value >> 8);
}

void put32(std::vector<uint8_t>& data, size_t offset, uint32_t value) {
    data[offset] = static_cast<uint8_t>(value);
    data[offset + 1] = static_cast<uint8_t>(value >> 8);
    data[offset + 2] = static_cast<uint8_t>(value >> 16);
    data[offset + 3] = static_cast<uint8_t>(value >> 24);
}

void put64(std::vector<uint8_t>& data, size_t offset, uint64_t value) {
    put32(data, offset, static_cast<uint32_t>(value));
    put32(data, offset + 4, static_cast<uint32_t>(value >> 32));
}

std::vector<uint8_t> make_pe() {
    std::vector<uint8_t> data(0x400, 0);
    data[0] = 'M';
    data[1] = 'Z';
    put32(data, 0x3c, 0x80);
    std::memcpy(data.data() + 0x80, "PE\0\0", 4);

    const size_t coff = 0x84;
    put16(data, coff, 0x8664);       // machine
    put16(data, coff + 2, 1);        // sections
    put32(data, coff + 4, 0x12345678); // timestamp
    put16(data, coff + 16, 0xf0);    // optional header size
    put16(data, coff + 18, 0x22);    // executable

    const size_t opt = 0x98;
    put16(data, opt, 0x20b);         // PE32+
    put32(data, opt + 16, 0x1000);   // entry point
    put32(data, opt + 20, 0x1000);   // base of code
    put64(data, opt + 24, 0x140000000);
    put32(data, opt + 32, 0x1000);   // section alignment
    put32(data, opt + 36, 0x200);    // file alignment
    put32(data, opt + 56, 0x2000);   // size of image
    put32(data, opt + 60, 0x200);    // size of headers
    put32(data, opt + 108, 16);      // number of data directories

    const size_t section = opt + 0xf0;
    std::memcpy(data.data() + section, ".text\0\0\0", 8);
    put32(data, section + 8, 0x200);   // virtual size
    put32(data, section + 12, 0x1000); // virtual address
    put32(data, section + 16, 0x200);  // raw size
    put32(data, section + 20, 0x200);  // raw offset
    put32(data, section + 36, 0x60000020);

    std::memset(data.data() + 0x200, 0xcc, 0x200);
    const uint8_t first[] = {0xde, 0xad, 0xbe, 0xef, 0x01, 0x02,
                             0x03, 0x04, 0x05, 0x06, 0x07, 0x08};
    std::memcpy(data.data() + 0x200 + 0x40, first, sizeof(first));
    const uint8_t second[] = {0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0xff,
                              0x11, 0x22, 0x33, 0x44};
    std::memcpy(data.data() + 0x200 + 0x80, second, sizeof(second));
    return data;
}

bool test_pe() {
    std::vector<uint8_t> data = make_pe();
    scan::PeInfo pe;
    if (!scan::parse_pe(data.data(), data.size(), pe)) return false;
    if (!pe.valid || pe.machine != 0x8664 || !pe.pe32_plus) return false;
    if (pe.image_base != 0x140000000 || pe.size_of_image != 0x2000) return false;
    if (pe.sections.size() != 1 || pe.sections[0].name != ".text") return false;
    if (!pe.sections[0].executable()) return false;
    if (!pe.sections[0].contains_rva(0x1040)) return false;
    if (scan::section_for_rva(pe, 0x1040) != &pe.sections[0]) return false;
    size_t length = 0;
    const uint8_t* section = scan::section_data(data.data(), data.size(), pe.sections[0], length);
    return section && length == 0x200;
}

bool test_patterns() {
    std::vector<uint8_t> data = make_pe();
    scan::PeInfo pe;
    if (!scan::parse_pe(data.data(), data.size(), pe) || pe.sections.size() != 1) return false;
    size_t length = 0;
    const uint8_t* bytes = scan::section_data(data.data(), data.size(), pe.sections[0], length);
    if (!bytes || length != 0x200) return false;

    scan::Pattern pattern;
    if (!pattern.parse("de ad be ef ? ? ? ? 05 06 07")) return false;
    std::vector<size_t> matches;
    bool capped = false;
    scan::find_matches(bytes, 0x200, pattern, 16, matches, &capped);
    if (matches.size() != 1 || matches[0] != 0x40 || capped) return false;

    std::vector<scan::Anchor> anchors = scan::make_anchors(pattern, 3);
    if (anchors.size() != 2 || anchors[0].run != "de ad be ef" ||
        anchors[1].run != "05 06 07")
        return false;

    scan::Pattern invalid;
    if (invalid.parse("c5 f")) return false;
    if (invalid.parse("zz")) return false;
    if (!invalid.parse("c5 fa ?")) return false;

    scan::Pattern second;
    if (!second.parse("aa bb cc dd ee ff 11 22 33 44")) return false;
    matches.clear();
    scan::find_matches(bytes, 0x200, second, 16, matches, &capped);
    return matches.size() == 1 && matches[0] == 0x80;
}

bool test_report() {
    scan::ExeReport exe;
    exe.relative_path = "game.exe";
    exe.basename = "game.exe";
    exe.verdict = "GAME";
    exe.pe_ok = true;
    exe.size = 0x400;
    exe.sha256 = "deadbeef";
    exe.machine = 0x8664;
    exe.pe32_plus = true;
    exe.size_of_image = 0x2000;
    exe.image_base = 0x140000000;

    scan::SiteReport site;
    site.name = "projection";
    site.pattern = "de ad be ef";
    site.match_count = 1;
    scan::Candidate candidate;
    candidate.rva = 0x1040;
    candidate.window_rva = 0x1030;
    candidate.section = ".text";
    candidate.window = "de ad be ef 01 02";
    site.matches.push_back(candidate);
    exe.sites.push_back(site);

    std::string report = scan::render_report({exe}, "game", "2026-12-08T00:00:00", "test");
    if (report.find("rlr_scan test") == std::string::npos) return false;
    if (report.find("likely game.exe") == std::string::npos) return false;
    if (report.find("site projection") == std::string::npos) return false;
    if (report.find("match rva=0x1040") == std::string::npos) return false;
    if (report.find("C:\\Users") != std::string::npos) return false;
    return true;
}

} // namespace

int main() {
    if (!test_pe()) return 1;
    if (!test_patterns()) return 2;
    if (!test_report()) return 3;
    return 0;
}
