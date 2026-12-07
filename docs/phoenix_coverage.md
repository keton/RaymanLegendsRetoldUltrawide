# Phoenix decode/re-encode coverage

Status for the supported Rayman Legends Retold Steam build. Counts come from
`tools/verify_phoenix.py` over an extracted `game_assets` tree on the
development machine; they are not committed game data.

## What is decoded now

| Layer | Coverage |
|---|---|
| SDPX container | Header, JSON payload, tail sizes, byte-identical re-encode |
| Tail type table | `u8` count, class CRC32, 16-byte class id, varint instance count |
| Root object | GUID, class CRC, bit count, presence mask, values offset |
| Widget instances | All four classes, full records, not prefix-only |
| Nested widget values | `ColorType`, `Color`, `PropertyValue`, `ComponentInstance`, `EffectInstance` |
| Enum assets | 48 `EnumAsset` bodies, 286 entries, 42 conversion rules; readable names remain sidecar/source-only |
| Model | `to_dict` / `from_dict` round-trip for decoded objects; opaque bytes preserved |

## Asset roots

| Root class | Magic | Count | Status |
|---|---|---:|---|
| `SceneTemplate` | `PHXSC` | 82 | Header decoded; body opaque |
| `ContainerWidgetTemplate` | `PHXWI` | 406 | Header decoded; widget records decoded; body opaque |
| `WidgetTypeTemplate` | `PHXBE` | 14 | Header decoded; body opaque |
| `GameObjectTemplate` | `PHXGO` | 211 | Header decoded; body opaque |
| `ComponentTemplate` | `PHXCP` | 36 | Header decoded; body opaque |
| `EffectTemplate` | `PHXEF` | 5 | Header decoded; body opaque |
| `EnumAsset` | `PHXEN` | 48 | Full decode/encode: `AssetType`, `EnumEntry` IDs, `ConversionRule`/`ConversionValue` |
| `ImageAsset` | `PHXIM` | 276 | Header decoded; body opaque (pixels are external DDS) |
| `TextStyleAsset` | `PHXTS` | 17 | Header decoded; body opaque |
| `ColorPaletteAsset` | `PHXPA` | 1 | Header decoded; body opaque |
| `FontAsset` | `PHXFT` | 12 | Header decoded; body opaque |
| `FontCharacterSetAsset` | `PHXCS` | 7 | Header decoded; body opaque |
| `FallbackFontAsset` | `PHXFF` | 6 | Header decoded; body opaque |
| `FallbackFontGroup` | `PHXEC` | 1 | Header decoded; body opaque |
| `LocalizedFontAsset` | `PHXLF` | 5 | Header decoded; body opaque |
| `FontDescriptorAsset` | `PHXFD` | 18 | Opaque, binary-only font data |

`root object bodies` means the value stream after the root header. They are
preserved byte-for-byte on encode. This is deliberate for the current goal:
layout work lives in widget records, not in scene/template metadata.

## Widget instances

| Class | Count | Status |
|---|---:|---|
| `ContainerWidgetInstance` | 689 | Full decode/encode |
| `GroupInstance` | 276 | Full decode/encode |
| `ImageWidgetInstance` | 450 | Full decode/encode, including UV/fill fields |
| `LabelWidgetInstance` | 168 | Full decode/encode, including text/layout fields |

The verifier also checks that decoded fields match the source JSON where the
JSON serializes them, and that `Effects`, `Components`, and `PropertyValues`
counts match. One-field edits on Image `UVScale` and Label `LineSpacing` change
only bytes inside the widget record and decode back.

## Opaque or deferred

| Family | Evidence | Why deferred | Revisit when |
|---|---|---|---|
| Root object bodies | 1,127 headers decoded; bodies preserved | Layout edits use widget records | Editing scene/template metadata |
| Data binders and converters | 7,573 `DataBinderInstance`, 4,814 `AssignConverterInstance` | Behavior graph, not layout | Editing bindings |
| Custom-property containers | 4,531 `CustomPropertyInstance` | Definitions live in GameObject/template bodies | Editing custom properties |
| Animation tracks and keys | 252 `AnimationInstance`, 2,151 `FloatKey`, 1,952 `Vector3Key` | Static HUD layout does not need playback data | Animated HUD work |
| Fonts and font descriptors | 49 assets; 18 `PHXFD` opaque, up to ~109 MB | Character/SDF payloads | Font metric or glyph edits |
| Scene array glue | bytes such as `01 eb 13 88 16 02 02` | Not needed to locate/edit widgets | Full scene synthesis |
| `ColorType` AnyValue beyond first object | Existing unknown | Only custom-property payloads | Custom-property editing |
| Game-system text data | 357 `.fruit` schemas, ~52k `.juice` | Separate subsystem | HUD/system config work |
| Shader source and packaging JSON | 1,106 `.h`/`.mshaders`; SKU config | Render/packaging, not asset serialization | Shader or packaging work |

## Verification

Run locally with an extracted tree:

```bash
python3 tools/verify_phoenix.py --assets ./game_assets
python3 tools/verify_phoenix.py --assets ./game_assets --limit 100
python3 tests/test_phoenix_synthetic.py
python3 tests/test_rule_synthetic.py
python3 tools/generate_golden_metadata.py --assets ./game_assets
python3 tests/test_rules_golden.py --assets ./game_assets
```

Expected corpus result: 1,145 assets (1,127 JSON, 18 opaque), 1,583 widgets
all full-record, 48 enum assets (286 entries, 42 conversion rules), 16,025
type-table entries, 1,127 root object headers, zero skipped widgets, and zero
round-trip mismatches.

Neither `.pnxgamedata` assets nor the extracted tree are committed. CI runs
only the synthetic and C tests; the descriptor and corpus checks skip when
`game_assets` is absent.
