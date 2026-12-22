# Aspect-ratio hooks

The DLL applies the universal aspect-ratio fix with four SafetyHook mid-hooks.
The game exe is not modified on disk, there is no fixed offset table, and no
code caves are written.

## Sites

The hooks are located by byte patterns in the mapped game image. Each pattern
must match exactly once; a missing or ambiguous match skips the aspect fix and
leaves the game unpatched.

| site | pattern | current RVA |
|---|---|---|
| projection | `c5 fa 10 0d ? ? ? ? c5 f2 5e d0 c5 ea 59 9e 04 01 00 00` | `0x1bd7fd3` |
| scale | `c5 fa 59 ee c5 52 5e 8e 04 01 00 00` | `0x1bd8650` |
| border (je at +4) | `83 79 0c 00 74 4b 48 83 c1 0c e8 ? ? ? ? c5 fa 7e 46 20` | `0x45710ab` |
| game camera (at +16) | `c5 fa 10 8e bc 00 00 00 c5 fa 10 96 c0 00 00 00 c5 fa 11 7c 24 20 48 89 d9 c5 f8 28 de e8` | `0xbdf332` |

These RVAs are from the 454,618,616-byte build; they move with the exe. The
mod matches the patterns, not the RVAs.

`?` is one wildcard byte in `hooking.patterns`.

## What each hook does

- projection: the site loads `1.0` into `xmm1`; the next instructions divide by
  the `tanf()` result and multiply by the aspect at `[this+0x104]`. The callback
  multiplies `xmm0` by `aspect * 9/16` before the replaced instruction runs.
- scale: the site multiplies by the `tanf()` result and divides by the aspect.
  The same callback scales `xmm0`, and the replaced instructions then compute
  the corrected values.
- border: the original patch turned `je` into `jmp`. The callback sets ZF, so
  the hooked `je` always branches.
- game camera: the site loads the engine game camera's FOV and aspect from
  `[rsi+0xbc]` and `[rsi+0xc0]`. The callback replaces a 16:9 aspect with the
  window aspect and leaves the FOV alone, so this camera's projection agrees
  with the widened render projection.

The projection and scale callbacks run only when the camera aspect matches the
window aspect. Shadow, light, UI, and reflection cameras have their own aspect
(a square shadow map is 1.0); widening them corrupts shadows. The window
aspect is read once from the largest visible window of the game process; that
handle is cached and only its client rect is re-read, every 2 s. A full
desktop enumeration runs again only while no window is cached yet (retried
every 250 ms) or after the cached window is destroyed, hidden, or has no
client area. No window enumeration or client-rect query happens on the
per-camera path. Before the
window exists, the aspect fix stays off; this only delays the fix by the
refresh interval, it never corrupts a frame that already had a good aspect.

The game camera keeps a hardcoded 16:9 aspect even when the render camera uses
the window aspect. RT shadows and the denoiser read the game camera, so leaving
it at 16:9 makes their projection disagree with the visible render and produces
the blocky shadow artefacts. The game-camera hook moves that camera to the
window aspect; the render FOV fix already preserves the 16:9 vertical field of
view, so the two projections then match.

SafetyHook copies and relocates the replaced instructions, including
RIP-relative operands, so no hand-written trampoline or code cave is needed.

## Runtime toggle (F9)

There is one aspect flag: forced stock (16:9) or the ultrawide fix. F9 flips
that same flag the cinematic detection uses, and the four hooks read it every
camera update, so the switch is immediate. Asset rules are unaffected. F9 is
registered as a system hotkey and only acts while the game window is
foreground; F9 elsewhere is ignored. If registration fails, the log records
`F9 hotkey registration failed err=N`. Debug builds also log the registration
result and each `F9 WM_HOTKEY` receipt.

```
aspect fix: forced 16:9 by F9
aspect fix: ultrawide by F9
```

The initial state is ultrawide (no forced stock). Because F9 is the same state
the detection writes, a later cinematic boundary still applies normally.

## Boss cinematic auto-stock

The dragon boss level ("Breathing Fire", map `tnt9`) has a sequence break that
appears to depend on the widened projection; see
[`sequence_breaks.md`](sequence_breaks.md). Two independent movie sets control
the forced stock state:

```c
// Movies that force stock (16:9) aspect when their playback ends.
static const CinematicMarker k_stock_movies[] = {
    { "cin0060", "tnt9 boss intro" },   // Breathing Fire: Grundermord intro
};

// Movies that return to the user's display when their playback starts.
static const CinematicMarker k_wide_movies[] = {
    { "cin0070", "tnt9 boss outro" },   // Breathing Fire: Grundermord outro
};
```

When a stock movie finishes, the game switches to stock. When a wide movie
starts, it returns to the user's display immediately, so the movie itself plays
wide. The forced state persists until one of those events or an overworld
asset. To add another level, add one row to either set.

Playback end is detected by the movie lookup heartbeat: the UI movie nodes
resolve their path every update frame while the player is alive. A 250 ms pause
in that heartbeat means playback ended, was skipped (holding B), or the player
went away. The cinematic itself plays in ultrawide; the switch happens when it
finishes.

### Overworld restore

The forced stock state is also cleared when an overworld asset page
decompresses:

| page | asset |
|---:|---|
| 12474 | `PHW_HUD_LumsCounterSubhub`, the subhub lums wallet (shared by all kingdoms) |
| 14706 | `hub_01_tnt_teensiesintrouble.levelshub` (internal id `Hub_01_TNT_TeensiesInTrouble`, fallback) |

Loading fades deliberately do not clear it: they also run mid-level, and a
mid-level fade must not cancel a forced aspect. So exiting a boss level
mid-fight returns the overworld to the user's display through the overworld
asset.

### Movie path hook

Webm pages are stored raw in the `.sdfdata` archives (verified by byte-for-byte
hits across the movie file), so the zstd hook never sees the video. The UI movie
nodes (`UI:WebmMovie`, `UI:WebmMovieAtFrame`, the HDR variants, and the
fullscreen sequence-player graphs) resolve their path and call one shared webm
lookup wrapper just before playback:

```
mov rcx,<movie path>
mov rdx,<out>
vzeroupper          ; hook here: rcx is the path
call <shared wrapper>
```

The wrapper lives in `.srdata` and is not plaintext when hooks install, so the
four `.data1` call sites are hooked instead:

```
4c 8d 7c 24 20 48 89 c1 4c 89 fa c5 f8 77 e8 ? ? ? ? 48 89 c3 48 8b 44 24 58
4c 8d 74 24 20 48 89 d9 4c 89 f2 c5 f8 77 e8 ? ? ? ? 48 89 c3 48 8b 44 24 58
48 8d 5c 24 20 48 89 f9 48 89 da c5 f8 77 e8 ? ? ? ? 48 89 c7 48 8b 44 24 58
4c 8d 74 24 20 4c 89 f2 c5 f8 77 e8 ? ? ? ? 48 89 c7 48 8b 44 24 58
```

Every distinct movie path is logged once, and `movie: lookups <n>` is written at
shutdown:

```
movie: playing steambot/baked/art/cinematics/cin0060_.../render/...webm
aspect fix: stock aspect forced at playback end: tnt9 boss intro
...
movie: playing steambot/baked/art/cinematics/cin0070_.../render/...webm
aspect fix: wide aspect at playback start: tnt9 boss outro
```

## Installation

`ensure_aspect_hooks` and `ensure_movie_hook` run in `DllMain` right after the
zstd hook, and are retried on the first zstd decompression. The vendored
SafetyHook patches code under a vectored-exception trap instead of suspending
threads, so the first attempt is safe under the loader lock; the retry only
covers a packer that decrypts or copies the code after `DllMain`. The zstd
signature scan immediately before them has already faulted the image pages in,
so the pattern passes reuse those pages.

The four aspect hooks are created disabled. If all patterns matched and every
hook was created, they are enabled together; on any failure the partial set is
destroyed and the game runs unpatched.

Log lines:

```
aspect ratio fix: installed ok
projection hook installed at <hex>
scale hook installed at <hex>
border hook installed at <hex>
game camera hook installed at <hex>
```

On failure the header is `aspect ratio fix: NOT installed` and each site
reports its state: `pattern found at <hex>`, or `has failed to install:
pattern not found` / `has failed to install: pattern matched <n> times,
expected 1`. When all patterns matched the header names the failed stage,
`aspect ratio fix: NOT installed: hook creation failed` or `... hook enable
failed`, and the sites stay `pattern found`. Every line is written on its own,
so a diagnostic block is never cut by the log's per-line limit.

## Updating for a new game build

1. Run `python3 tests/test_signature.py aspect` and
   `python3 tests/test_signature.py movie` (or `ctest -R signature`). They read
   the patterns from `src/aspect_ratio_fix.cpp` and `src/movie_hook.cpp`,
   rebuild the mapped image, and require one match per site. Without
   `./game_data` they print `SKIP`.
2. If a pattern no longer matches, locate the new site and update the pattern
   in the source that uses it. Keep RIP-relative and call displacements as
   `?` wildcards; the surrounding opcodes are the stable part.
3. Rebuild and check `aspect ratio fix: installed ok` and
   `movie hook [<n>] installed at <hex>` in `dinput8_log.txt`.
4. Confirm the projection at 32:9, the border behaviour, shadows, and that the
   boss intro / outro log lines appear when those cinematics play.

## SafetyHook source

`external/safetyhook` is the v0.7.0 amalgamated release with Zydis
(`safetyhook-amalgamated-zydis.zip`): `safetyhook.cpp`, `safetyhook.hpp`,
`Zydis.c`, `Zydis.h`, plus the upstream license. It is compiled directly into
the DLL; there is no submodule or configure-time download.

`safetyhook.cpp` is compiled with `-fno-exceptions`. SafetyHook reports errors
with `std::expected` and never throws; without the flag Clang emits a
13-byte `_ZTSSt9exception` COMDAT that conflicts with GCC's padded 16-byte one
in the mingw `libstdc++.a`, which the linker reports as a duplicate section.

## Risks

- These are compiler-generated sequences. A real recompile can change them,
  especially the register allocation around `tanf()`. The wildcarded site
  patterns survive layout changes but not changed instruction selection.
- The window-aspect guard uses the client rect of the largest visible window
  in the game process. A borderless fullscreen window is required for a
  meaningful value; a minimized or zero-size window leaves the fix off for
  those frames.
- The fix targets 16:9 and wider. Narrower aspects are not converted.
- The border hook assumes the matched `je` is the only branch that needs
  forcing; the 20-byte pattern keeps it anchored to the right comparison.
- The movie hook depends on the movie node's register setup (`rcx` = resolved
  path) and on the movie path containing `cin0060`/`cin0070`. A new build or a
  changed cinematic layout stops the match; nothing is misapplied, the level
  just keeps the wide aspect.
- Playback end is a 250 ms heartbeat gap, not an engine callback: a pause or a
  hitch longer than that during a cinematic would end it early. The engine
  resolves the path every update frame, so the margin is large in practice.
- The overworld gates only fire when the asset page actually decompresses. An
  asset the engine keeps cached across a level load cannot clear the forced
  state; the subhub lums counter and the hub levelshub are both gated as
  independent chances.
