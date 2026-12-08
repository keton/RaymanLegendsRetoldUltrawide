// Hook-site signatures shared by the mod and the diagnostic scanner
// (tools/scan). The scanner must look for exactly what the DLL hooks, so the
// patterns and hook offsets live here and nowhere else.
#pragma once

// The projection site loads 1.0 into xmm1 and then divides by the tan result.
// Context: vmovss xmm1,[1.0]; vdivss xmm2,xmm1,xmm0; vmulss xmm3,xmm2,[rsi+0x104].
inline constexpr char projection_pattern[] =
    "c5 fa 10 0d ? ? ? ? c5 f2 5e d0 c5 ea 59 9e 04 01 00 00";

// The scale site multiplies by the tan result and divides by the aspect.
inline constexpr char scale_pattern[] =
    "c5 fa 59 ee c5 52 5e 8e 04 01 00 00";

// Matches the cmp and the je at +4.
inline constexpr char border_pattern[] =
    "83 79 0c 00 74 4b 48 83 c1 0c e8 ? ? ? ? c5 fa 7e 46 20";

// The game camera loads FOV and aspect, then calls the camera update. The
// hook at +16 runs after both loads and before the call.
inline constexpr char game_camera_pattern[] =
    "c5 fa 10 8e bc 00 00 00 c5 fa 10 96 c0 00 00 00 c5 fa 11 7c 24 20 48 89 d9 c5 f8 28 de e8";

// Entry signature of the zstd wrapper: the 14-byte prologue followed by the
// argument moves. The prologue alone matches hundreds of other functions.
inline constexpr char zstd_signature[] =
    "41 57 41 56 41 54 56 57 55 53 48 83 EC 40 "
    "44 89 CD 4D 89 C7 89 D3 49 89 CE";

struct PatternSite {
    const char* name;
    const char* pattern;
    unsigned int hook_offset;
};

// Keep this order: attribute fix installs the sites in it.
inline constexpr PatternSite aspect_sites[] = {
    { "projection", projection_pattern, 0 },
    { "scale", scale_pattern, 0 },
    { "border", border_pattern, 4 },
    { "game camera", game_camera_pattern, 16 },
};
