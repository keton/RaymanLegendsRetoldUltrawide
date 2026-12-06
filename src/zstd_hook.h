// Zstd decompressor hook, the byte-rule engine it applies, and debug page dumps.
#pragma once
#include <windows.h>

// Find the zstd decompressor by its byte signature in the game exe image from
// game_image_base() and install the hook at the match. `self` locates the
// patches/dumps folders next to this DLL in debug builds.
void install_zstd_hook(HMODULE self);

// Log the dump counters (debug builds) and how many rules ever matched.
void report_shutdown(void);

// Rule engine. The C tests drive it directly, bypassing file/baked loading.
#define MAX_RULES 64
typedef struct {
    const unsigned char* find;
    const unsigned char* replace;
    unsigned int size;
    char name[48];
} ByteRule;
extern ByteRule g_rules[MAX_RULES];
extern int g_rule_count;
extern int g_rules_loaded;
extern unsigned char g_rule_already_logged[MAX_RULES];
extern int g_rule_match_total;

// Fill g_rules once: debug builds scan patches\*.rule next to this DLL, release
// builds copy the baked arrays.
void load_rules(void);

// Replace every occurrence of each loaded rule's pattern in a decompressed page.
void apply_rules(unsigned char* page, unsigned int len);
