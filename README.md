# Rayman Legends Retold HUD Patcher

Runtime byte patches on the engine's decompressed Snowdrop pages. No game
files are changed.

## Builds

| file | rules | dumps | log |
|---|---|---|---|
| `bin/dinput8.dll` | baked from `patches/rules/*.rule` | none | short |
| `bin/dinput8_debug.dll` | `dinput8_patches\rules\*.rule` | `dumps/json`, `dumps/bin`, `dumps/patched` | detailed |

`./build.sh` builds both, bakes the release rules, and runs
`tools/test_c_rule.sh` under Wine.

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
See `patches/rules/README.md`.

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
Rayman HUD Patcher 1.0 release
hook: zstd ok
rules: 3 baked
  [0] baked_onboarding_generic_scale
  [1] baked_onboarding_move_scale
  [2] baked_onboarding_murphy_scale
match: [0] baked_onboarding_generic_scale page=f756a24462df5e4e hits=1 off=57319
...
matched 3/3 rules
```

Debug adds `SDPX ...` lines, a `PATCH ...` line for every matching page, and a
`dumps: json=... bin=... patched=...` summary.

## Install

Copy `bin/dinput8.dll` next to `RaymanLegendsRetold_steam.exe`. The release
build needs no rules folder. Remove the DLL to restore the game.

For the debug build, copy `bin/dinput8_debug.dll` as `dinput8.dll` and put the
rules in `dinput8_patches\rules\`.

## Limitations

- Same page length: the replacement must keep the decompressed page size.
- A match spanning two decompressed pages is not seen.
- Rules and hook RVAs are tied to the supported exe build; regenerate or
  re-verify after a game update.
