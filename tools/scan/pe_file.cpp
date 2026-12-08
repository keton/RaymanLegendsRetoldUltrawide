#include "pe_file.h"

#include <algorithm>
#include <cstring>

namespace scan {
namespace {

uint16_t rd16(const uint8_t* p) {
    return static_cast<uint16_t>(p[0] | (static_cast<uint16_t>(p[1]) << 8));
}

uint32_t rd32(const uint8_t* p) {
    return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) | (static_cast<uint32_t>(p[3]) << 24);
}

uint64_t rd64(const uint8_t* p) {
    return static_cast<uint64_t>(rd32(p)) | (static_cast<uint64_t>(rd32(p + 4)) << 32);
}

std::string section_name(const uint8_t* p) {
    size_t n = 0;
    while (n < 8 && p[n] != 0) n++;
    std::string name(reinterpret_cast<const char*>(p), n);
    for (unsigned char c : name) {
        if (c < 0x20 || c > 0x7e) return "?";
    }
    return name;
}

} // namespace

bool Section::executable() const {
    return (characteristics & 0x20000000u) != 0;
}

bool Section::contains_rva(uint32_t rva) const {
    uint32_t size = virtual_size ? virtual_size : raw_size;
    return rva >= virtual_address && rva - virtual_address < size;
}

bool parse_pe(const uint8_t* data, size_t size, PeInfo& out) {
    out = PeInfo{};
    if (!data || size < 0x40) {
        out.error = "file too small for a DOS header";
        return false;
    }
    if (data[0] != 'M' || data[1] != 'Z') {
        out.error = "missing MZ header";
        return false;
    }
    uint32_t pe = rd32(data + 0x3c);
    if (pe > size || size - pe < 24) {
        out.error = "e_lfanew outside the file";
        return false;
    }
    if (std::memcmp(data + pe, "PE\0\0", 4) != 0) {
        out.error = "missing PE signature";
        return false;
    }

    const uint8_t* coff = data + pe + 4;
    out.machine = rd16(coff);
    uint16_t section_count = rd16(coff + 2);
    out.timestamp = rd32(coff + 4);
    uint16_t optional_size = rd16(coff + 16);
    if (section_count == 0 || section_count > 96) {
        out.error = "implausible section count";
        return false;
    }

    const uint8_t* opt = data + pe + 24;
    if (optional_size < 64 || static_cast<size_t>(opt - data) + optional_size > size) {
        out.error = "optional header outside the file";
        return false;
    }
    uint16_t magic = rd16(opt);
    if (magic == 0x20b) {
        out.pe32_plus = true;
        if (optional_size < 112) {
            out.error = "PE32+ optional header too small";
            return false;
        }
        out.image_base = rd64(opt + 24);
    } else if (magic == 0x10b) {
        out.pe32_plus = false;
        if (optional_size < 96) {
            out.error = "PE32 optional header too small";
            return false;
        }
        out.image_base = rd32(opt + 28);
    } else {
        out.error = "unknown optional header magic";
        return false;
    }
    out.entry_point = rd32(opt + 16);
    out.size_of_image = rd32(opt + 56);
    out.checksum = rd32(opt + 64);

    const uint8_t* table = opt + optional_size;
    size_t table_bytes = static_cast<size_t>(section_count) * 40;
    if (static_cast<size_t>(table - data) + table_bytes > size) {
        out.error = "section table outside the file";
        return false;
    }
    out.sections.reserve(section_count);
    for (uint16_t i = 0; i < section_count; i++) {
        const uint8_t* h = table + i * 40;
        Section s;
        s.name = section_name(h);
        s.virtual_size = rd32(h + 8);
        s.virtual_address = rd32(h + 12);
        s.raw_size = rd32(h + 16);
        s.raw_offset = rd32(h + 20);
        s.characteristics = rd32(h + 36);
        out.sections.push_back(std::move(s));
    }
    out.valid = true;
    return true;
}

const Section* section_for_rva(const PeInfo& pe, uint32_t rva) {
    for (const Section& s : pe.sections) {
        if (s.contains_rva(rva)) return &s;
    }
    return nullptr;
}

const uint8_t* section_data(const uint8_t* data, size_t size, const Section& section,
                            size_t& length) {
    length = 0;
    if (!data || section.raw_offset >= size || section.raw_size == 0) return nullptr;
    size_t available = size - section.raw_offset;
    size_t mapped = section.virtual_size ? section.virtual_size : section.raw_size;
    size_t n = std::min<size_t>(section.raw_size, available);
    n = std::min(n, mapped);
    if (n == 0) return nullptr;
    length = n;
    return data + section.raw_offset;
}

std::string machine_name(uint16_t machine) {
    switch (machine) {
        case 0x014c: return "x86";
        case 0x8664: return "amd64";
        case 0xaa64: return "arm64";
        default: return "unknown";
    }
}

} // namespace scan
