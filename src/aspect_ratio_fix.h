// Static patches to aspect-ratio constants in the game exe image.
#pragma once

// Preflight every site and patch the ones that still hold the original bytes.
// Returns 0 when the image is a different build or a write failed.
int apply_exe_patches(char* image);

// Apply the patches once, retrying at most twice. Safe under a lock because
// the first zstd call can race with the attach attempt.
void ensure_exe_patches(void);
