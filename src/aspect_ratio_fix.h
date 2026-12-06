// Pattern-located aspect-ratio hooks.
#pragma once

// Scale the tan() result to the 16:9 reference: tan * aspect * 9/16. Both
// hooked sites expect this value; 16:9 is a no-op and 32:9 doubles it.
static inline float aspect_reference_tan(float tan_value, float aspect) {
    return tan_value * aspect * (9.0f / 16.0f);
}

// Install the projection, scale, and border hooks once. Called from DllMain
// and retried from the zstd hook for a packer that decrypts code late.
void ensure_aspect_hooks(void);
