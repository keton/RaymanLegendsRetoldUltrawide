// Pattern-located aspect-ratio hooks.
#pragma once

#include <math.h>

// Scale the tan() result to the 16:9 reference: tan * aspect * 9/16. Both
// hooked sites expect this value; 16:9 is a no-op and 32:9 doubles it.
static inline float aspect_reference_tan(float tan_value, float aspect) {
    return tan_value * aspect * (9.0f / 16.0f);
}

// The aspect field only matches the window on the render camera. Shadow,
// light, UI and reflection cameras carry their own aspect (often 1.0 for a
// square shadow map); scaling those is what corrupts shadows.
static inline int aspect_matches_screen(float aspect, float screen) {
    return screen > 0.0f && fabsf(aspect - screen) < 0.01f;
}

// The engine also builds a game camera (used by RT shadows and the denoiser)
// with a hardcoded 16:9 aspect. Move that camera to the window aspect so its
// projection agrees with the widened render projection. Its FOV stays put:
// the render fix already preserves the 16:9 vertical field of view.
static inline int game_camera_needs_screen_aspect(float aspect, float screen) {
    return screen > 16.0f / 9.0f + 0.001f &&
           fabsf(aspect - 16.0f / 9.0f) < 0.01f;
}

// Install the projection, scale, border, and game-camera hooks once. Called
// from DllMain and retried from the zstd hook for a packer that decrypts code
// late.
void ensure_aspect_hooks(void);

// Start the F9 toggle thread. While disabled the four hooks pass the engine's
// values through unchanged (stock aspect); rules injected by the zstd hook stay
// applied.
void start_aspect_toggle_hotkey(void);
