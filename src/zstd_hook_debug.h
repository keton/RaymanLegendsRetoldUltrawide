// Debug build extensions for the zstd hook.
//
// zstd_hook_debug.cpp implements these and is linked only into
// dinput8_debug.dll. The release build never compiles that file; the matching
// calls in zstd_hook.cpp are inside DEBUG_BUILD blocks.
#pragma once
#include "zstd_hook.h"

// This DLL, set by install_zstd_hook. Debug page dumps resolve dumps\ next to it.
extern HMODULE g_self_module;

// Rule-engine observations, called by zstd_hook.cpp in debug builds.
void zstd_hook_observe_page_begin(const unsigned char* page, unsigned int len);
void zstd_hook_observe_rule_hit(int rule_index, const ByteRule* rule, unsigned int hits,
                                unsigned int first_offset, unsigned long long page_hash);
void zstd_hook_observe_shutdown(void);

// Log the first decompressed page's result and capacity.
void zstd_hook_debug_log_first_page_sizes(long long result, unsigned int capacity, const void* dst);
