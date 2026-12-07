// Debug build extensions for the zstd hook.
//
// Linked only into dinput8_debug.dll. It dumps decompressed Phoenix pages and
// logs the patch trail; release has none of this and uses the same baked rules.
#include "zstd_hook_debug.h"
#include "utils.h"
#include <string.h>

#if DEBUG_BUILD

static volatile long g_dump_json;

// List each gated rule that matched no page this run.
static void log_gate_misses(void) {
    char line[160]; char* out = line;
    for (int i = 0; i < g_rule_count; i++) {
        if (!g_rules[i].page_len) continue;
        if (__atomic_load_n(&g_rule_gate_seen[i], __ATOMIC_RELAXED)) continue;
        out = line;
        out = append_str(out, "gate: ["); out = append_dec(out, i); out = append_str(out, "] ");
        out = append_str(out, g_rules[i].name);
        out = append_str(out, " matched no page this run");
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
}

// SDPX is the container magic for every .pnxgamedata, JSON and binary-only.
// The PHX* magic belongs to the baked tail and can land in a later 64 KiB
// chunk, so recognising it keeps the tail page that the SDPX chunk lacks.
static int is_sdpx_page(const unsigned char* page, unsigned int len) {
    return len >= 20 && !memcmp(page, "SDPX", 4);
}

static int has_phoenix_tail(const unsigned char* page, unsigned int len) {
    unsigned int i = 0;
    while (i + 5 <= len) {
        const unsigned char* hit = (const unsigned char*)memchr(page + i, 'P', len - i - 4);
        if (!hit) return 0;
        i = (unsigned int)(hit - page);
        if (hit[1] == 'H' && hit[2] == 'X') {
            switch (((unsigned int)hit[3] << 8) | hit[4]) {
                case ('S' << 8) | 'C':  // SceneTemplate
                case ('W' << 8) | 'I':  // ContainerWidgetTemplate
                case ('G' << 8) | 'O':  // GameObjectTemplate
                case ('I' << 8) | 'M':  // ImageAsset
                case ('E' << 8) | 'N':  // EnumAsset
                case ('C' << 8) | 'P':  // ComponentTemplate
                case ('C' << 8) | 'S':  // FontCharacterSetAsset
                case ('F' << 8) | 'T':  // FontAsset
                case ('T' << 8) | 'S':  // TextStyleAsset
                case ('P' << 8) | 'A':  // ColorPaletteAsset
                case ('E' << 8) | 'F':  // EffectTemplate
                case ('E' << 8) | 'C':  // FallbackFontGroup
                case ('F' << 8) | 'F':  // FallbackFontAsset
                case ('L' << 8) | 'F':  // LocalizedFontAsset
                case ('B' << 8) | 'E':  // WidgetTypeTemplate
                case ('F' << 8) | 'D':  // FontDescriptorAsset
                    return 1;
            }
        }
        i++;
    }
    return 0;
}

// Queue one page for dumps\json\page_<size>_<hash>.json. The writer thread
// creates the directory and does the write.
static int dump_page(const unsigned char* page, unsigned int len, unsigned long long hash) {
    WCHAR path[300];
    DWORD path_len = GetModuleFileNameW(g_self_module, path, 300);
    if (!path_len || path_len >= 250) return 0;
    WCHAR* dir_end = dll_dir_end(path);
    char file_name[80]; char* name_out = file_name;
    name_out = append_str(name_out, "page_"); name_out = append_dec(name_out, len);
    name_out = append_str(name_out, "_"); name_out = append_hex(name_out, hash);
    name_out = append_str(name_out, ".json"); *name_out = 0;
    WCHAR* out = append_wide_ascii(dir_end, "dumps\\json\\");
    append_wide_ascii(out, file_name);
    return queue_file_write(path, page, len);
}

// Log the SDPX header and dump the SDPX chunk or a chunk carrying a PHX* tail.
static void dump_interesting_page(const unsigned char* page, unsigned int len) {
    int sdpx = is_sdpx_page(page, len);
    if (!sdpx && !has_phoenix_tail(page, len)) return;
    unsigned long long content_hash = fnv1a64(page, len);
    if (sdpx) {
        unsigned int json_len = *(const unsigned int*)(page + 12);
        unsigned int tail_len = *(const unsigned int*)(page + 16);
        char line[160]; char* out = line;
        out = append_str(out, "SDPX page="); out = append_dec(out, len);
        out = append_str(out, " json="); out = append_dec(out, json_len);
        out = append_str(out, " tail="); out = append_dec(out, tail_len);
        out = append_str(out, " hash="); out = append_hex(out, content_hash);
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
    if (dump_page(page, len, content_hash))
        __atomic_add_fetch(&g_dump_json, 1, __ATOMIC_RELAXED);
}

void zstd_hook_observe_page_begin(const unsigned char* page, unsigned int len) {
    dump_interesting_page(page, len);
}

// Log every occurrence: a debug run wants the full patch trail.
void zstd_hook_observe_rule_hit(int rule_index, const ByteRule* rule, unsigned int hits,
                                unsigned int first_offset, unsigned long long page_hash) {
    char line[224]; char* out = line;
    out = append_str(out, "PATCH page="); out = append_hex(out, page_hash);
    out = append_str(out, " rule="); out = append_dec(out, rule_index);
    out = append_str(out, " hits="); out = append_dec(out, hits);
    out = append_str(out, " off="); out = append_dec(out, first_offset);
    out = append_str(out, " name="); out = append_str(out, rule->name);
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

void zstd_hook_debug_log_first_page_sizes(long long result, unsigned int capacity, const void* dst) {
    // The first page proves the capacity/length assumption in the log; if a
    // run reports result == 1, this hook must fall back to dst_size.
    static int logged;
    if (logged || !dst) return;
    logged = 1;
    char line[96]; char* out = line;
    out = append_str(out, "zstd: result="); out = append_dec(out, (ULONGLONG)result);
    out = append_str(out, " capacity="); out = append_dec(out, capacity);
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

void zstd_hook_observe_shutdown(void) {
    char line[96]; char* out = line;
    out = append_str(out, "dumps: json=");
    out = append_dec(out, (ULONGLONG)__atomic_load_n(&g_dump_json, __ATOMIC_RELAXED));
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
    log_gate_misses();
}

#endif  // DEBUG_BUILD
