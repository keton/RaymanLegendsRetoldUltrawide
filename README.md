# Rayman Legends Retold Ultrawide Fix

One `dinput8.dll` for ultrawide play: the universal aspect-ratio fix applied
in memory plus runtime byte patches for the HUD prompts. The prompt scale is
currently tuned for 32:9; see the known issue below. No game files are
changed.

## AI disclosure

Reverse engineered and coded by AI. All insights about game asset formats, what to patch, how and where come from project's author.

So far play tested on Steam build 26720422 in Linux/Proton environment.

## Builds

| file | rules | dumps | log |
|---|---|---|---|
| `bin/dinput8.dll` | baked from `rules/*.rule` | none | short |
| `bin/dinput8_debug.dll` | `rules\*.rule` | `dumps/json`, `dumps/bin`, `dumps/patched` | detailed |

`./build.sh` builds both, bakes the release rules, and runs
`tools/test_c_rule.sh` and `tools/test_exe_patch.sh` under Wine.

## Install

Copy `bin/dinput8.dll` next to `RaymanLegendsRetold_steam.exe`. The release
build needs no rules folder and does not modify the exe; remove the DLL to
restore the game.

For the debug build, copy `bin/dinput8_debug.dll` as `dinput8.dll` and put the
rules in `rules\`.

## What the runtime loads

A decompressed HUD page is an `SDPX` container:

```
SDPX | ver | flags | jsonSize | tailSize | source JSON | PHXS baked graph
```

The `.fruit` manifest (`include phoenix/system/phoenixdata.fruit`) maps the
scene to `steambot/baked/phoenix/assets/<guid>.pnxgamedata` and says
`mySourceFormat Json`. The engine loads the **baked graph**, not the JSON.
That is why patching the JSON has no runtime effect.

The baked graph stores a widget transform as ten little-endian floats:
`Position.xyz, Pivot.xyz, 0, Scale.xyz`. The three onboarding widgets are at
`PHXS+0x60a`, `+0x720`, `+0x82d` (Scale part) in
`page_62319_f756a24462df5e4e`. The rules rewrite `1.0` to `0.5`, the
16:9-equivalent at 32:9 (the exe aspect scale is 2.0).

## Hook

`dinput8.dll` is a proxy. Its `DirectInput8Create` forwards to the system DLL.
At load it verifies the engine's zstd prologue at RVA `0x31d380`, installs an
inline hook, and on every decompressed page replaces matching bytes in the
destination buffer before returning it to the loader. A different exe build
logs `hook: zstd SKIP` and leaves the game unpatched.

## Aspect fix

The DLL also applies the universal projection fix from `exe_aspect.json` in
memory. The JSON holds the five file offsets and the before/after bytes for
the five sites (three calls/jumps, two code caves); `src/exe_aspect_patches.h`
is generated from it at build time. The patcher maps the offsets through the
PE section table, preflights every site, and writes only original to
universal. It runs in `DllMain`, with one retry on the first zstd call.

The exe file is not modified. If the game is already patched (universal or the
local `hudcanvas` variant), the DLL logs `exe: aspect already patched` and
leaves it alone. An unknown build logs `exe: aspect skipped` and runs
unpatched. See `docs/exe_patches.md` for the table, hashes, and update steps.
No separate exe patcher is required.

## Known issue: prompt scale is static 32:9

The three onboarding rules are a static `Scale = 0.5`. That is the inverse of
the 32:9 aspect scale (2.0) and is **not** an aspect-independent fix.

- 32:9: correct.
- 21:9: the prompt is about 34% smaller than it should be (the correct inverse
  is `16/21 ≈ 0.762`).
- 16:9: not targeted; half size.

The aspect-ratio patch itself works at 21:9. The root cause is
`AspectRatio_Width` on the three onboarding widgets. The proper fix is the
baked `PHXS` enum (`Width` -> `Smallest`/`None`), which is not mapped yet, or
a runtime aspect-aware scale. Until then the release is 32:9-tuned.

## Rule format

Text-safe base64 with comments, one rule per file:

```
# PHS_HUD_OnboardingPrompt / OnboardingGenericPrompt
# Baked PHXS transform: Scale 1.0 -> 0.5 for 32:9
find=<base64>
replace=<base64>
```

Same decoded length; every occurrence replaced. The debug build reads the
folder. The release build embeds the same files as byte arrays at build time.
See `rules/README.md`.

## Generating a rule

1. Run the debug build and collect `dumps/json/page_<size>_<hash>`.
2. Find the `.fruit` manifest in `dumps/bin`; it names the baked graph.
3. In the `PHXS` tail, locate the widget record by packing the JSON
   `Position`/`PivotPoint` values as little-endian floats and searching.
4. Use the ten-float record as `find`; change the last three floats (Scale)
   in `replace`.
5. Base64 both, add the source comment, and test with `tools/test_rule.py`.

## Logs

Release (`dinput8_log.txt`, truncated each run):

```
Rayman Legends Retold Ultrawide Fix 1.0 release
hook: zstd ok
exe: aspect ok
rules: 3 baked
  [0] baked_onboarding_generic_scale
  [1] baked_onboarding_move_scale
  [2] baked_onboarding_murphy_scale
match: [0] baked_onboarding_generic_scale page=f756a24462df5e4e hits=1 off=57319
...
matched 3/3 rules
```

Debug adds per-site `exe site ...` lines, `SDPX ...` lines, a `PATCH ...` line
for every matching page, and a `dumps: json=... bin=... patched=...` summary.

## Limitations

- Same page length: the replacement must keep the decompressed page size.
- A match spanning two decompressed pages is not seen.
- Rules, hook RVAs, and the exe aspect table are tied to the supported exe
  build; regenerate or re-verify after a game update.
- The local `hudcanvas` exe has one extra HUD constant patch not in
  `exe_aspect.json`; the DLL leaves it alone.
