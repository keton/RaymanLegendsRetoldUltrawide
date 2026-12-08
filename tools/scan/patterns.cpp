#include "patterns.h"

#include <algorithm>
#include <cctype>
#include <cstdio>

namespace scan {
namespace {

int hex_value(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

bool matches_at(const uint8_t* data, const Pattern& pattern) {
    for (size_t i = 0; i < pattern.bytes.size(); i++) {
        if (pattern.mask[i] && data[i] != pattern.bytes[i]) return false;
    }
    return true;
}

struct Run {
    size_t start = 0;
    size_t length = 0;
};

} // namespace

bool Pattern::parse(std::string_view text) {
    bytes.clear();
    mask.clear();
    source.assign(text);
    size_t i = 0;
    while (i < text.size()) {
        while (i < text.size() && std::isspace(static_cast<unsigned char>(text[i]))) i++;
        if (i >= text.size()) break;
        if (text[i] == '?') {
            bytes.push_back(0);
            mask.push_back(0);
            i++;
            continue;
        }
        int hi = hex_value(text[i]);
        if (hi < 0 || i + 1 >= text.size()) return false;
        int lo = hex_value(text[i + 1]);
        if (lo < 0) return false;
        bytes.push_back(static_cast<uint8_t>((hi << 4) | lo));
        mask.push_back(0xff);
        i += 2;
    }
    return valid();
}

size_t find_matches(const uint8_t* data, size_t size, const Pattern& pattern,
                    size_t max_matches, std::vector<size_t>& offsets, bool* capped) {
    if (capped) *capped = false;
    if (!data || !pattern.valid() || pattern.bytes.size() > size) return 0;
    const size_t last = size - pattern.bytes.size();
    size_t found = 0;
    for (size_t i = 0; i <= last; i++) {
        if (!matches_at(data + i, pattern)) continue;
        offsets.push_back(i);
        found++;
        if (found >= max_matches) {
            if (capped && i != last) *capped = true;
            break;
        }
    }
    return found;
}

std::vector<Anchor> make_anchors(const Pattern& pattern, size_t min_length) {
    std::vector<Run> runs;
    size_t i = 0;
    while (i < pattern.mask.size()) {
        if (pattern.mask[i] == 0) {
            i++;
            continue;
        }
        size_t start = i;
        while (i < pattern.mask.size() && pattern.mask[i] != 0) i++;
        if (i - start >= min_length) runs.push_back({start, i - start});
    }
    std::sort(runs.begin(), runs.end(), [](const Run& a, const Run& b) {
        if (a.length != b.length) return a.length > b.length;
        return a.start < b.start;
    });

    std::vector<Anchor> anchors;
    for (const Run& run : runs) {
        std::string text = hex_bytes(pattern.bytes.data() + run.start, run.length);
        bool duplicate = false;
        for (const Anchor& existing : anchors) {
            if (existing.run == text) {
                duplicate = true;
                break;
            }
        }
        if (duplicate) continue;
        anchors.push_back({text, run.length});
    }
    return anchors;
}

std::string hex_bytes(const uint8_t* data, size_t size) {
    std::string out;
    out.reserve(size * 3);
    char token[4];
    for (size_t i = 0; i < size; i++) {
        std::snprintf(token, sizeof(token), "%02x", data[i]);
        if (i) out.push_back(' ');
        out.append(token, 2);
    }
    return out;
}

} // namespace scan
