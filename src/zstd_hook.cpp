// Zstd decompressor hook. The patch runs at the engine's decompressor, after
// it writes the decompressed page and before the loader consumes it.
//
// This is the release build. The debug DLL additionally links
// zstd_hook_debug.cpp; the #if DEBUG_BUILD blocks below are the only points
// where the shared engine calls into it.
#include "zstd_hook.h"
#include "zstd_hook_debug.h"
#include "main.h"
#include "aspect_ratio_fix.h"
#include "movie_hook.h"
#include "cinematic_watch.h"
#include "utils.h"
#include "Hooking.Patterns.h"
#include "rules_baked.h"
#include <string.h>

#ifndef DEBUG_BUILD
#define DEBUG_BUILD 0
#endif

HMODULE g_self_module;             // this DLL, for the debug dumps folder
static int g_zstd_hook_installed;
static void* g_zstd_trampoline;    // original 14 prologue bytes + jump back

ByteRule g_rules[MAX_RULES];
int g_rule_count;
int g_rules_loaded;
unsigned char g_rule_already_logged[MAX_RULES];  // one "match:" line per rule
unsigned char g_rule_gate_seen[MAX_RULES];       // page= gate passed at least once
int g_rule_match_total;

// Copy the baked rules into g_rules. Both builds use the same rules.
static const char* load_baked_rules(void) {
    g_rule_count = BAKED_RULE_COUNT;
    for (int i = 0; i < g_rule_count; i++) {
        g_rules[i].find = g_baked_rules[i].find;
        g_rules[i].replace = g_baked_rules[i].repl;
        g_rules[i].size = g_baked_rules[i].n;
        g_rules[i].page_len = g_baked_rules[i].page_len;
        g_rules[i].page_off = g_baked_rules[i].page_off;
        int len = 0;
        for (; g_baked_rules[i].name[len] && len < 47; len++) g_rules[i].name[len] = g_baked_rules[i].name[len];
        g_rules[i].name[len] = 0;
    }
    return "baked";
}

// Log the first hit per rule: page hash, hit count, and first offset.
static void log_rule_match(int rule_index, const ByteRule* rule, unsigned int hits,
                           unsigned int first_offset, unsigned long long page_hash) {
    char line[192]; char* out = line;
    out = append_str(out, "match: ["); out = append_dec(out, rule_index); out = append_str(out, "] ");
    out = append_str(out, rule->name);
    out = append_str(out, " page="); out = append_hex(out, page_hash);
    out = append_str(out, " hits="); out = append_dec(out, hits);
    out = append_str(out, " off="); out = append_dec(out, first_offset);
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

// Log the rule count and source, then each rule's index and name.
static void log_rule_list(const char* source) {
    char line[160]; char* out = line;
    out = append_str(out, "rules: "); out = append_dec(out, g_rule_count); *out++ = ' ';
    out = append_str(out, source);
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
    for (int i = 0; i < g_rule_count; i++) {
        out = line;
        out = append_str(out, "  ["); out = append_dec(out, i); out = append_str(out, "] ");
        out = append_str(out, g_rules[i].name);
        if (g_rules[i].page_len) {
            out = append_str(out, " page="); out = append_dec(out, g_rules[i].page_len);
            *out++ = ','; out = append_dec(out, g_rules[i].page_off);
        } else {
            out = append_str(out, " ungated");
        }
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
}

// Fill g_rules once from the baked arrays.
void load_rules(void) {
    if (g_rules_loaded) return;
    g_rules_loaded = 1;
    log_rule_list(load_baked_rules());
}

// The find patterns start with the 16-byte object GUID, which is enough to
// recognise the rule's page without scanning it.
#define RULE_GATE_BYTES 16

// page_len 0 means no gate (test rules) and scans every page.
static int rule_page_matches(const ByteRule* rule, const unsigned char* page, unsigned int len) {
    if (!rule->page_len) return 1;
    if (len != rule->page_len) return 0;
    if (rule->page_off + rule->size > len) return 0;
    unsigned int prefix = rule->size < RULE_GATE_BYTES ? rule->size : RULE_GATE_BYTES;
    return memcmp(page + rule->page_off, rule->find, prefix) == 0;
}

// Replace every occurrence of each rule whose page gate matches. The first hit
// per rule is logged once; debug builds add their own output through the
// observation hooks. The page hash is computed lazily, only on a real match.
unsigned int apply_rules(unsigned char* page, unsigned int len) {
    load_rules();
    cinematic_note_level_page(page, len);
#if DEBUG_BUILD
    zstd_hook_observe_page_begin(page, len);
#endif
    unsigned long long page_hash = 0;
    int have_hash = 0;
    unsigned int hits_total = 0;
    for (int i = 0; i < g_rule_count; i++) {
        ByteRule* rule = &g_rules[i];
        // -1 = ungated, 0 = gate mismatch, 1 = gate matched.
        int gated = rule->page_len ? rule_page_matches(rule, page, len) : -1;
        if (gated == 0) continue;
        if (gated == 1) __atomic_store_n(&g_rule_gate_seen[i], 1, __ATOMIC_RELAXED);
        unsigned int hits = 0, first_offset = 0;
        unsigned char* cursor = page;
        unsigned int remaining = len;
        for (;;) {
            unsigned char* hit = find_bytes(cursor, remaining, rule->find, rule->size);
            if (!hit) break;
            if (!hits) first_offset = (unsigned int)(hit - page);
            // First replacement on the page: hash it while still unmodified,
            // so the logged page= always names the page the loader delivered.
            if (!have_hash) { page_hash = fnv1a64(page, len); have_hash = 1; }
            memcpy(hit, rule->replace, rule->size);
            hits++;
            cursor = hit + rule->size;
            remaining = len - (unsigned int)(cursor - page);
        }
        if (!hits) continue;
        hits_total += hits;
        if (!__atomic_exchange_n(&g_rule_already_logged[i], 1, __ATOMIC_ACQ_REL)) {
            __atomic_add_fetch(&g_rule_match_total, 1, __ATOMIC_RELAXED);
            log_rule_match(i, rule, hits, first_offset, page_hash);
        }
#if DEBUG_BUILD
        zstd_hook_observe_rule_hit(i, rule, hits, first_offset, page_hash);
#endif
    }
    return hits_total;
}

typedef long long (__stdcall *zstd_decompress_fn)(void*, unsigned int, void*, unsigned int, void*, void*, void*);

// Replacement for the engine's zstd decompressor: run the original through the
// trampoline, then patch the decompressed page in place.
static long long __stdcall zstd_hook(void* src, unsigned int src_size, void* dst, unsigned int dst_size,
                                     void* zstd_arg1, void* zstd_arg2, void* zstd_arg3) {
    ensure_aspect_hooks();
    ensure_movie_hook();
    long long result = ((zstd_decompress_fn)g_zstd_trampoline)(src, src_size, dst, dst_size, zstd_arg1, zstd_arg2, zstd_arg3);
#if DEBUG_BUILD
    zstd_hook_debug_log_first_page_sizes(result, dst_size, dst);
#endif
    // dst_size is the destination capacity; the return value is the decompressed
    // byte count. A negative result is a zstd error, so treat it as a full page.
    unsigned int page_len = dst_size;
    if (result >= 0 && (unsigned long long)result <= dst_size) page_len = (unsigned int)result;
    if (dst && page_len) apply_rules((unsigned char*)dst, page_len);
    return result;
}

// Overwrite the first `prologue_len` bytes at `target` with `mov rax, hook;
// jmp rax`, after copying them plus a jump back into a fresh trampoline.
static int install_trampoline_hook(DWORD64 target, void* hook, int prologue_len, void** trampoline_out) {
    unsigned char* code = (unsigned char*)target;
    if (prologue_len < 12) return 0;
    void* mem = VirtualAlloc(0, 64, 0x3000, PAGE_EXECUTE_READWRITE);
    if (!mem) {
        log_line("hook: install failed, VirtualAlloc failed");
        return 0;
    }
    unsigned char* trampoline = (unsigned char*)mem;
    for (int i = 0; i < prologue_len; i++) trampoline[i] = code[i];
    trampoline[prologue_len] = 0x48; trampoline[prologue_len + 1] = 0xB8;
    *(DWORD64*)(trampoline + prologue_len + 2) = (DWORD64)(target + prologue_len);
    trampoline[prologue_len + 10] = 0xFF; trampoline[prologue_len + 11] = 0xE0;
    DWORD old_protect = 0;
    if (!VirtualProtect(code, prologue_len, PAGE_EXECUTE_READWRITE, &old_protect)) {
        VirtualFree(mem, 0, MEM_RELEASE);
        log_line("hook: install failed, VirtualProtect failed");
        return 0;
    }
    code[0] = 0x48; code[1] = 0xB8;
    *(DWORD64*)(code + 2) = (DWORD64)hook;
    code[10] = 0xFF; code[11] = 0xE0;
    for (int i = 12; i < prologue_len; i++) code[i] = 0x90;
    VirtualProtect(code, prologue_len, old_protect, &old_protect);
    FlushInstructionCache(GetCurrentProcess(), code, prologue_len);
    *trampoline_out = mem;
    return 1;
}

// Log the signature scan result: the site count, or the found RVA on success.
static void log_zstd_hook_result(unsigned int matches, const unsigned char* target) {
    char line[96]; char* out = line;
    if (matches == 1) {
        out = append_str(out, "hook: zstd ok rva=");
        out = append_hex(out, (ULONGLONG)(target - (const unsigned char*)game_image_base()));
    } else {
        out = append_str(out, "hook: zstd SKIP (signature matches=");
        out = append_dec(out, matches);
        *out++ = ')';
    }
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

// Entry signature of the zstd wrapper: the 14-byte prologue followed by the
// argument moves. The prologue alone matches hundreds of other functions.
static const char zstd_signature[] =
    "41 57 41 56 41 54 56 57 55 53 48 83 EC 40 "
    "44 89 CD 4D 89 C7 89 D3 49 89 CE";

// Find the wrapper by signature and hook its entry. The scan covers the
// mapped game module, so no RVA is assumed.
void install_zstd_hook(HMODULE self) {
    g_self_module = self;
    if (g_zstd_hook_installed) return;
    hook::pattern pattern(game_image_base(), zstd_signature);
    unsigned int matches = (unsigned int)pattern.size();
    if (matches != 1) { log_zstd_hook_result(matches, 0); return; }
    unsigned char* code = pattern.get(0).get<unsigned char>();
    if (!install_trampoline_hook((DWORD64)code, (void*)zstd_hook, 14, (void**)&g_zstd_trampoline)) return;  // reason already logged
    g_zstd_hook_installed = 1;
    log_zstd_hook_result(1, code);
}

// Log how many rules ever matched and how many gates passed, then let the
// build variant add its shutdown output. Called from DllMain on detach.
void report_shutdown(void) {
    char line[128]; char* out = line;
    out = append_str(out, "matched "); out = append_dec(out, g_rule_match_total);
    out = append_str(out, "/"); out = append_dec(out, g_rule_count); out = append_str(out, " rules");
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));

    cinematic_report();

    int gated_rules = 0, passed_rules = 0;
    for (int i = 0; i < g_rule_count; i++) {
        if (!g_rules[i].page_len) continue;
        gated_rules++;
        if (__atomic_load_n(&g_rule_gate_seen[i], __ATOMIC_RELAXED)) passed_rules++;
    }
    if (gated_rules) {
        out = line;
        out = append_str(out, "gate: passed "); out = append_dec(out, passed_rules);
        out = append_str(out, "/"); out = append_dec(out, gated_rules);
        out = append_str(out, " rules");
        *out++ = '\r'; *out++ = '\n';
        write_log(line, (DWORD)(out - line));
    }
#if DEBUG_BUILD
    zstd_hook_observe_shutdown();
#endif
}
