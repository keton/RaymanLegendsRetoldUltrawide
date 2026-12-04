# File formats

Observed on the supported Rayman Legends Retold Steam build (446,763,512-byte
exe, Snowdrop data version 25.5.0/25.5.1, SDF toc version 43).

## Archive: `sdf.sdftoc` + `sdf-A-*.sdfdata`

- `steambot/sdf/pc/data/sdf.sdftoc` is a zlib-compressed tree. Header:
  `"WEST"`, u32 version, u32 uncompressed size, u32 compressed size.
- The toc maps each asset to a part (`sdf-A-XXXX`), start offset, uncompressed
  size, per-page compressed sizes, and codec.
- `.sdfdata` is a sequence of 64 KiB uncompressed pages. Each page is a zstd
  frame (magic `28 b5 2f fd`) or raw. The loader reads exactly the compressed
  size recorded in the toc.
- Observed for `PHS_HUD_OnboardingPrompt`, `sdf-A-0013.sdfdata`:

| page | file offset | compressed | decompressed |
|---|---|---|---|
| 1814 | 47137464 | 6586 | 65536 |
| 1815 | 47144050 | 8467 | 62319 |

The decompressed bytes are identical to the live dumps. The engine's CPU
zstd wrapper is at exe `+0x31d380` (see `hooks.md`).

## SDPX container

A decompressed HUD page begins with a 20-byte header:

```
+0  "SDPX"
+4  u32 version = 1
+8  u32 flags = 1
+12 u32 jsonSize
+16 u32 tailSize
```

Then `jsonSize` bytes of source JSON (pretty-printed, CRLF, plus a 3-byte pad
`0d 0a 00`) followed by `tailSize` bytes of `PHXS` baked graph.

OnboardingPrompt live dumps:

| piece | dump | bytes |
|---|---|---|
| SDPX + JSON start | `dumps/json/page_65536_f9bf1602f531480.json` | `20 + 65516` |
| JSON end + pad + PHXS | `dumps/json/page_62319_f756a24462df5e4e.json` | `55798 + 3 + 6518` |

- Joined JSON: 121314 bytes, CRLF, sha256
  `69645e4b6650ffb2d037ff47acfa7bbf26595905cf878f3fefee3afa3b5819c1`.
- SDPX `jsonSize = 121317` (121314 + 3 pad), `tailSize = 6518`.
- The `PHXS` tail starts at page-2 offset `55801`.

## `.fruit` manifest

The baked asset index is a text asset under
`phoenix/system/phoenixdata.fruit`. It appears in `dumps/bin` when it names a
HUD asset. Example (`dumps/bin/page_2905_...`):

```
include phoenix/system/phoenixdata.fruit

Scene PHS_HUD_OnboardingPrompt
{
	myDataFile steambot/baked/phoenix/assets/dc816b5f-c424-4f05-a38f-489047fcc5c9.pnxgamedata
	myType Scene
	myName PHS_HUD_OnboardingPrompt
	myGuid 4F05C424DC816B5FC9C5FC4790488FA3
	mySourceFormat Json
	mySourceMD5Juice 4103C8F515413836B40E6A193451C53F
	mySourceMD5Data 00BD95B7D8AFAE74B3C93BB987A27EC8
	myPhoenixCoreVersion 96.0.7
	myPhoenixBakeVersion 5
	mySourceDependencies { ... }
}
```

Key consequence: the runtime loads `myDataFile` (the baked `pnxgamedata`), not
the source JSON. `mySourceFormat Json` describes the source only. Patching the
source JSON has no runtime effect. The same applies to localization: the source
`loc-string` text asset is not the compiled text the runtime renders.

The manifest GUID is a byte-rearranged form of the JSON `ObjectID`; do not
expect the raw JSON GUID bytes in the baked graph.

## PHXS baked graph

- Starts with `PHXS`; the payload is a compact binary object graph.
- Primitive values are little-endian. A widget transform is ten contiguous
  floats: `Position.xyz, Pivot.xyz, 0, Scale.xyz`.
- The graph is not fully decoded. The transform is the reliable anchor because
  its floats match the source JSON exactly.
- OnboardingPrompt tail (6518 bytes) widget records:

| widget | record offset | Scale offset | Position / Pivot |
|---|---|---|---|
| `OnboardingGenericPrompt` | `0x5ee` | `0x60a` | `(770.802856,-548.904968,0)` / `(105.795334,50,0)` |
| `OnboardingMove` | `0x704` | `0x720` | `(770.802856,531.095032,0)` / `(105.795334,50,0)` |
| `OnboardingMurphyHalfJoycon` | `0x811` | `0x82d` | `(0,-1080,0)` / `(169.863388,50,0)` |

- All three Scale triplets are `1.0,1.0,1.0`. The installed rules change them
  to `0.5,0.5,0.5`, the 16:9-equivalent at 32:9 (the exe aspect scale is 2.0).
- The 40-byte rule find is these ten floats; the replace changes the last
  twelve bytes.
- The tail also contains 12 `1.0` floats: nine Scale values plus three
  `AlphaTint` values. Count them when locating a record; do not patch all
  `1.0` values blindly.

## Rule format

Text file, one rule per `.rule`:

```
# source comment
find=<base64 of the bytes to find>
replace=<base64 of the bytes to write>
```

- Same decoded length; every occurrence on the page is replaced.
- Repo source: `rules/*.rule`.
- Release build bakes them via `tools/bake_rules.py` into
  `src/rules_baked.h`; the debug build loads
  `rules\*.rule` next to the DLL.
- Detailed format notes: `rules/README.md`.
- The installed onboarding rules are a static 0.5 scale tuned for 32:9; at
  21:9 the prompts are smaller than intended. See `rules/README.md`.

## Locating a new widget record

1. Dump the live page with the debug DLL; get the SDPX page and the tail page.
2. Read the `.fruit` manifest to identify the asset and baked path.
3. Take the JSON `Position`/`PivotPoint` values, pack each as
   `struct.pack('<f', value)`, and search the `PHXS` tail.
4. The ten-float record starts there; the last three floats are `Scale`.
5. Build the 40-byte `find` and the same with the new Scale; base64 both.
6. Verify the snippet is unique in the page and test with
   `tools/test_rule.py --page <dump> --rules-dir rules --apply`.

## External tooling / format family

The Snowdrop container and binary graph are a known family:

- QuickBMS `ubisoft_sdf.bms`: archive extraction.
- SnowplowCLI: SDF extractor (C#).
- Galanthus: Snowdrop file library (container/decryption).
- DTZxPorter Hunter: exports assets and decompiles binary graph objects to
  their text format (TD/TD2/AFOP/XDEF/SWOL).
- Raindrop / Universal Snowdrop Modloader: loose-file asset loading.

None lists this Rayman build, but the formats match the same family.

## Unknowns

- The full `PHXS` object graph (property IDs, enums, layout flags) is not
  decoded. Transforms and fixed-width scalars are the practical anchors.
- The graph layout can move after a game update. Re-generate snippets from a
  new dump; do not hardcode file offsets into the DLL.
- Page length and SDPX sizes are fixed; only same-length edits are safe.
- Matches spanning two decompressed pages are not applied by the current
  loader.
