// Read-only PE32/PE32+ header and section access for the scanner.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace scan {

struct Section {
    std::string name;
    uint32_t virtual_address = 0;
    uint32_t virtual_size = 0;
    uint32_t raw_offset = 0;
    uint32_t raw_size = 0;
    uint32_t characteristics = 0;

    bool executable() const;
    bool contains_rva(uint32_t rva) const;
};

struct PeInfo {
    bool valid = false;
    std::string error;
    uint16_t machine = 0;
    uint32_t timestamp = 0;
    uint32_t checksum = 0;
    uint32_t entry_point = 0;
    uint32_t size_of_image = 0;
    uint64_t image_base = 0;
    bool pe32_plus = false;
    std::vector<Section> sections;
};

bool parse_pe(const uint8_t* data, size_t size, PeInfo& out);
const Section* section_for_rva(const PeInfo& pe, uint32_t rva);

// Raw bytes the loader would see for this section, clamped to the file. The
// returned length is the amount after the virtual-size clamp; nullptr means the
// section has no readable bytes.
const uint8_t* section_data(const uint8_t* data, size_t size, const Section& section,
                            size_t& length);

std::string machine_name(uint16_t machine);

} // namespace scan
