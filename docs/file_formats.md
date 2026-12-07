# File formats

Observed on Rayman Legends Retold: the 446,763,512-byte Steam build 26720422
(Snowdrop data version 25.5.0/25.5.1, SDF toc version 43) and the
454,618,616-byte update, which moved exe RVAs but decompressed the onboarding
pages identically. Play tested on both in Linux/Proton.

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

File offsets and compressed sizes are package-specific and can change between
builds; the decompressed page lengths and rule anchors are what the mod uses.
The decompressed bytes are identical to the live dumps. The engine's CPU zstd
wrapper is located by signature at load time (see `hooks.md`); in the
454,618,616-byte build it is at exe `+0x31d2c0` (`+0x31d380` in the previous
build).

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
`0d 0a 00`) followed by `tailSize` bytes of `PHX*` baked graph.

OnboardingPrompt live dumps:

| piece | dump | bytes |
|---|---|---|
| SDPX + JSON start | `dumps/json/page_65536_f9bf1602f531480.json` | `20 + 65516` |
| JSON end + pad + PHXSC | `dumps/json/page_62319_f756a24462df5e4e.json` | `55798 + 3 + 6518` |

- Joined JSON: 121314 bytes, CRLF, sha256
  `69645e4b6650ffb2d037ff47acfa7bbf26595905cf878f3fefee3afa3b5819c1`.
- SDPX `jsonSize = 121317` (121314 + 3 pad), `tailSize = 6518`.
- The `PHXSC` tail starts at page-2 offset `55801`.

## Phoenix text sidecars (`.pnx*`)

`.fruit` is the schema language, not the per-asset manifest. The schema is
`phoenix/system/phoenixdata.fruit`; per-asset metadata lives in text sidecars:

| Extension | Contents | Count |
|---|---|---:|
| `.pnxasset` | Widget, Image, Component, Effect, TextStyle, font assets | 804 |
| `.pnxgameobject` | GameObject and its custom properties | 211 |
| `.pnxscene` | Scene metadata and dependency graph | 82 |
| `.pnxenum` | EnumAsset entries | 48 |

There is one sidecar per `.pnxgamedata` (1,145 total), plus 82
`.pnxscenedep` fast-load dependency lists. `.pnxenum` entries pair
`myName` with `myUniqueId`; the baked `EnumAsset` stores only the numeric
`UniqueId`, so the sidecar is the readable name source.

A `.pnxscene` example:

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
the source JSON. `mySourceFormat Json` describes the source only; 1,127
sidecars are `Json` and 18 are `Binary` (`PHXFD` fonts). Patching the source
JSON has no runtime effect. The same applies to localization: the source
`loc-string` text asset is not the compiled text the runtime renders.

The sidecar GUID is a byte-rearranged form of the JSON `ObjectID`; do not
expect the raw JSON GUID bytes in the baked graph. `myPhoenixCoreVersion`
(96.x) is the editor/tool version and is not the Snowdrop data version (25.5).
`presetdata.juice` is a global preset index of GUIDs and baked paths;
`datapathsconfig.juice` points at `phoenix/formatdescriptors` and
`phoenix/system/PhoenixData.fruit`.

## PHX* baked graph

- Starts with a `PHX*` magic (`PHXSC` for the onboarding scene); the payload is
  a compact binary object graph.
- Primitive values are little-endian. A widget transform is ten contiguous
  floats: `Position.xyz, Pivot.xyz, 0, Scale.xyz`.
- The widget record layout is decoded for all four instance classes:
  class CRC32, bit count, presence mask, transform, layout enums, nested values,
  and class-specific Image/Label tails. See `phoenix_format.md` for the
  specification and the `tools/phoenix/` library for the reader/writer.
- The tail header type table is decoded: `u8` count, then per entry a class
  CRC32, 16-byte class id, and varint instance count. Header bytes are
  preserved on encode.
- `EnumAsset` root bodies are decoded and re-serialized: `AssetType`,
  `EnumEntry` unique IDs, and `ConversionRule`/`ConversionValue` payloads.
  Readable entry names are not in the baked graph; use the `.pnxenum` sidecar.
- OnboardingPrompt tail (6518 bytes) widget records:

| widget | record offset | values offset | Scale offset | Position / Pivot |
|---|---|---|---|---|
| `OnboardingGenericPrompt` | `0x5d5` | `0x5ee` | `0x60a` | `(770.802856,-548.904968,0)` / `(105.795334,50,0)` |
| `OnboardingMove` | `0x6eb` | `0x704` | `0x720` | `(770.802856,531.095032,0)` / `(105.795334,50,0)` |
| `OnboardingMurphyHalfJoycon` | `0x7f8` | `0x811` | `0x82d` | `(0,-1080,0)` / `(169.863388,50,0)` |

- All three Scale triplets are `1.0,1.0,1.0` and the installed rules leave them
  unchanged. The rules change AspectRatio from Width (2) to Height (3).
- The installed 90-byte rule anchor starts at the record offset (GUID, class
  CRC, bit count, presence mask) and ends after AspectRatio.
  `tools/phoenix_graph.py rule` emits that form.
- The earlier 40-byte transform form started at the values offset and changed
  the last twelve bytes; it is kept here for comparison only.
- The tail also contains 12 `1.0` floats: nine Scale values plus three
  `AlphaTint` values. Count them when locating a record; do not patch all
  `1.0` values blindly.

## Rule format

Rules are byte replacements in decompressed pages. The file format and the
current installed rules are in `patches/README.md`; the generation workflow is
in `rule_workflow.md`.

Every release rule also carries `page=<len>,<off>`: the decompressed page it
belongs to and the offset of its anchor. Before scanning, the loader checks
that length and the first 16 bytes of `find` at that offset, which keeps
unrelated streamed pages from being searched. Both values describe the
decompressed asset, not the container: a recompressed or differently packed
copy of the same game data keeps working, while a re-baked asset changes them
and the rule must be regenerated.

## Locating a new widget record

`tools/phoenix_graph.py rule` automates the modern 90-byte record anchor. The
manual ten-float method below produces the older 40-byte transform form and
remains useful for inspecting or recreating it.

1. Dump the live page with the debug DLL; get the SDPX page and the tail page.
2. Read the `.pnxscene` sidecar (schema `phoenix/system/phoenixdata.fruit`) to
   identify the asset and baked path.
3. Take the JSON `Position`/`PivotPoint` values, pack each as
   `struct.pack('<f', value)`, and search the `PHX*` tail.
4. The ten-float record starts there; the last three floats are `Scale`.
5. To reproduce the older form, build the 40-byte `find` and the same with the
   new Scale; base64 both.
6. Verify the snippet is unique in the page and test with
   `tests/test_rule.py --page <dump> --rules-dir patches --apply`. Rules gated
   to another page length are skipped.

## Asset extraction

The `./game_assets` tree used for this work was produced with the Rayman
Legends Retold fork of Galanthus:
[keton/Galanthus, branch `dev/RaymanLegendsRetold`](https://github.com/keton/Galanthus/tree/dev/RaymanLegendsRetold).

`./game_assets` is a local symlink to an extraction; it is not part of this
repository and is absent in CI. Use that fork to unpack a matching game install
again after a game update. Then run `tools/verify_phoenix.py` (defaults to
`./game_assets`) against the new tree, regenerate rules from the new assets if
a page hash changed, and refresh the golden metadata with
`tools/generate_golden_metadata.py`. Finally run
`tests/test_rules_golden.py --assets ./game_assets`; it must report every rule
as a match.

## External tooling / format family

The Snowdrop container and binary graph are a known family:

- QuickBMS `ubisoft_sdf.bms`: archive extraction.
- SnowplowCLI: SDF extractor (C#).
- Galanthus: Snowdrop file library (container/decryption); see the Rayman
  Legends Retold fork above.
- DTZxPorter Hunter: exports assets and decompiles binary graph objects to
  their text format (TD/TD2/AFOP/XDEF/SWOL).
- Raindrop / Universal Snowdrop Modloader: loose-file asset loading.

None lists this Rayman build, but the formats match the same family.

## Unknowns

- Scene-level array glue and root object bodies remain opaque; widget records,
  the type table, and root headers are decoded. See `phoenix_format.md`.
- Fonts, binders, converters, and animation tracks are preserved byte-for-byte
  but not modeled; see `phoenix_coverage.md`.
- The graph layout can move after a game update. Re-generate snippets from a
  new dump; do not hardcode file offsets into the DLL.
- Page length and SDPX sizes are fixed; only same-length edits are safe.
- Matches spanning two decompressed pages are not applied by the current
  loader.
