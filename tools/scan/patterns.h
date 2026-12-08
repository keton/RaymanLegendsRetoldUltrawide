// Pattern parsing and masked byte scanning for the scanner. This is
// deliberately independent of the mod's Hooking.Patterns copy: the scanner
// only needs `?` wildcards and reports raw offsets/RVAs.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace scan {

struct Pattern {
    std::vector<uint8_t> bytes;
    std::vector<uint8_t> mask;
    std::string source;

    bool parse(std::string_view text);
    bool valid() const { return !bytes.empty() && bytes.size() == mask.size(); }
};

// Find masked matches in one buffer. Stops after `max_matches` and returns the
// number found; `capped` is set when the scan stopped early.
size_t find_matches(const uint8_t* data, size_t size, const Pattern& pattern,
                    size_t max_matches, std::vector<size_t>& offsets, bool* capped);

struct Anchor {
    std::string run; // space-separated lowercase hex
    size_t length = 0;
};

// Maximal exact-byte runs of a pattern, longest first, no duplicates. Runs
// shorter than min_length are dropped.
std::vector<Anchor> make_anchors(const Pattern& pattern, size_t min_length);

std::string hex_bytes(const uint8_t* data, size_t size);

} // namespace scan
