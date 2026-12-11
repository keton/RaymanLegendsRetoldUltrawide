# Phoenix baked graph format (SDPX / PHX*)

Status: reconstructed from the retail Rayman Legends Retold build. Per-type
coverage and corpus counts live in `phoenix_coverage.md`; the command-line
tools are `tools/phoenix_graph.py` and `tools/verify_phoenix.py`, backed by the
library in `tools/phoenix/`.
For the rule-creation workflow, see `rule_workflow.md`.

The source JSON inside an SDPX asset is authoring data. The retail runtime
loads the tail graph, so a change to the JSON alone does nothing. This document
describes that tail and the fields needed to edit widgets without blind byte
searches.

## SDPX container

```
+0   "SDPX"
+4   u32 version   (1)
+8   u32 flags     (1 = JSON source present, 0 = binary-only)
+12  u32 jsonSize
+16  u32 tailSize
+20  jsonSize bytes
+20+jsonSize  tailSize bytes  (starts with a PHX* magic)
```

With `flags = 1` the first payload is UTF-8 JSON, normally pretty-printed with
CRLF and padded with `0d 0a 00` to `jsonSize`. Parse it with
`json.JSONDecoder().raw_decode`; `json.loads` rejects the pad.

With `flags = 0` there is no source JSON. The 18 observed assets are all
`PHXFD` font descriptors (fallback character sets), the largest over 100 MB.
Their bytes are preserved verbatim.

## Artifact pairs used for reconstruction

The SDPX container is what the game decompresses into memory, so an extracted
`.pnxgamedata` is directly comparable to a live page dump. The two onboarding
assets used throughout this document are:

| Asset | SDPX file | jsonSize | tailSize |
|---|---|---:|---:|
| `PHS_HUD_OnboardingPrompt` | `steambot/baked/phoenix/assets/dc816b5f-c424-4f05-a38f-489047fcc5c9.pnxgamedata` | 121317 | 6518 |
| `PHS_HUD_SequencePrompt` | `steambot/baked/phoenix/assets/a2bc5e17-244a-4de3-bfae-168a08576c0d.pnxgamedata` | 114530 | 7336 |

The joined live JSON for the first asset (`work/hits/PHS_HUD_OnboardingPrompt.json`,
sha256 `69645e4b...b5819c1`) matches the JSON payload in the extracted SDPX
file. The three baked widgets sit at values offsets `0x5ee`, `0x704`, and
`0x811` in the 6518-byte tail; their record offsets are `0x5d5`, `0x6eb`, and
`0x7f8`. The installed rules use the record offsets. The text sidecar
(`.pnxscene`; schema `phoenix/system/phoenixdata.fruit`) maps the asset name
to this baked path.

## Tail header

The tail starts with a five-byte magic. The last two letters identify the root
asset type:

| Magic | Root class |
|---|---|
| `PHXSC` | `SceneTemplate` |
| `PHXWI` | `ContainerWidgetTemplate` |
| `PHXGO` | `GameObjectTemplate` |
| `PHXIM` | `ImageAsset` |
| `PHXEN` | `EnumAsset` |
| `PHXCP` | `ComponentTemplate` |
| `PHXCS` | `FontCharacterSetAsset` |
| `PHXFT` | `FontAsset` (`SlugFontAsset` / `GraffitiFontAsset`) |
| `PHXTS` | `TextStyleAsset` (for example `SlugTextStyleAsset`) |
| `PHXPA` | `ColorPaletteAsset` |
| `PHXEF` | `EffectTemplate` |
| `PHXEC` | `FallbackFontGroup` |
| `PHXFF` | `FallbackFontAsset` |
| `PHXLF` | `LocalizedFontAsset` |
| `PHXBE` | `WidgetTypeTemplate` |
| `PHXFD` | `FontDescriptorAsset` (binary-only font data) |

All observed tails share these eleven bytes at offsets 5..15:

```
19 05 01 09 01   ce f4 b1 ba f0 1c
```

`19 05` matches the 25.5 data version. Offset 16 starts the type table:

```
u8                typeCount
typeCount × {
  u32             class CRC32
  16 bytes        class id (stable per class, not the descriptor ObjectID)
  varint          instance count
}
```

The table is ordered, starts with the root and its base classes, and the
instance counts match the number of objects of each class in the tail (observed
maximum 503). The 16-byte class id is stable across assets but its derivation
is still unknown. The eleven bytes at 5..15 and the table are preserved
byte-for-byte on encode; the root object is located by `GUID + class CRC`.

## Identifiers

Classes, and some property values, are identified by standard CRC32 (zlib) of
the class name:

| Name | CRC32 |
|---|---|
| `ContainerWidgetInstance` | `0f561333` |
| `GroupInstance` | `fa702d0c` |
| `ContainerWidgetTemplate` | `da06bd6e` |
| `GroupTemplate` | `2f208351` |
| `SceneTemplate` | `1795cb2b` |
| `ColorType` | `33d396c1` |
| `Color` | `a79767ed` |
| `PropertyValue` | `2df5f3e4` |
| `ComponentInstance` | `51a18126` |
| `ComponentTemplate` | `84f12f7b` |

GUIDs are 16-byte UUIDs in little-endian disk order
(`uuid.UUID(...).bytes_le`).

## Object record grammar

Every object, including the scene root and every widget, is serialized as:

```
GUID16            ObjectID
u32               CRC32(class name)
u8                bitCount
ceil(bitCount/8)  presence mask, MSB first
values            one value for each set mask bit, in compiled order
```

For every widget class the mask is all ones except bit 0, which corresponds to
a property the compiler does not serialize (the object `Name` for widgets).
The masks are stable per class:

| Class | bitCount | mask |
|---|---:|---|
| `ContainerWidgetInstance` | 31 | `7ffffffe` |
| `GroupInstance` | 29 | `7ffffff8` |
| `ImageWidgetInstance` | 38 | `7ffffffffc` |
| `LabelWidgetInstance` | 56 | `7fffffffffffff` |

Nested objects use the same class-CRC/bitCount/mask shape but are introduced
by the two-byte marker `02 00`:

```
02 00
u32 class CRC32
u8  bitCount
    mask bytes
    values
```

## Value encodings

| Type | Encoding |
|---|---|
| Bool | `u8` 0 or 1 |
| Enum | `u32` little-endian |
| Float | IEEE-754 `f32` |
| Vector2 | 2 × `f32` |
| Vector3 | 3 × `f32` |
| Vector4 | 4 × `f32` |
| Color | `u8` R, G, B |
| String | unsigned LEB128 length; if length > 0, `u8` flags then UTF-8 bytes |
| ObjectID | 16-byte GUID |
| Reference | `u8` present; if present, `u32` target class CRC + GUID16 |
| Array | `u8` count, then that many elements |

Observed string flags are `1` for ASCII and `3` for a non-ASCII payload (`•`).
An empty string is a single `00` length byte with no flags byte. Lengths of 128 or more use the usual 7-bit continuation form, for example 2668 is `ec 14`.

References encode both the target's concrete class and its ObjectID. For
example a widget `Template` reference is:

```
01 6e bd 06 da <16-byte GUID>
   ^^^^^^^^^^ CRC32("ContainerWidgetTemplate")
```

## Widget property order

All widget subclasses share the same prefix. Offsets are relative to the first
byte after the mask (`valuesOffset` in the library):

| Offset | Field | Encoding |
|---:|---|---|
| 0 | Position | Vector3 |
| 12 | PivotPoint | Vector3 |
| 24 | RotationAngle | f32 |
| 28 | Scale | Vector3 |
| 40 | ConsiderSize | Bool |
| 41 | AnchorPoint | enum u32 |
| 45 | XRepositioning | enum u32 |
| 49 | YRepositioning | enum u32 |
| 53 | WidthResizing | enum u32 |
| 57 | HeightResizing | enum u32 |
| 61 | AspectRatio | enum u32 |
| 65 | ColorTint | `ColorType` object |
| after | AlphaTint | f32 |
| after | BlendingMode | enum u32 |
| after | Visible | Bool |
| after | Masked | Bool |
| after | MaskMode | enum u32 |
| after | ActivateLayer | Bool |
| after | PropertyValues | `PropertyValue[]` |
| after | GameObjectTemplate | Reference |
| after | EnumEntry | u32 |
| after | Effects | `EffectInstance[]` |
| after | Components | `ComponentInstance[]` |
| after | NameCrc | u32 = CRC32(Name) |
| after | Name | String |
| after | ZIndex | u32 |
| after | IsStatic | Bool |

`ContainerWidgetInstance` then writes `Template` (ref), `WidgetType` (ref),
`CurrentGameObject` (ref), and `CurrentEnumValue` (u32).
`GroupInstance` writes a single `GroupTemplate` ref instead.

`ImageWidgetInstance` appends:

| Field | Encoding |
|---|---|
| Image | Reference |
| DynamicImageId | String |
| TextureFiltering | enum u32 |
| TextureAddressingMode | enum u32 |
| UVOffset | Vector2 |
| UVScale | Vector2 |
| UVRotation | f32 |
| UVApplyRotationAfterScale | Bool |
| DynamicImageSizing | enum u32 |
| FillMode | enum u32 |

`LabelWidgetInstance` appends:

| Field | Encoding |
|---|---|
| Text | String |
| DisplayedText | String |
| Html | Bool |
| VisualsAffectLineHeight | Bool |
| LocalizationId | String |
| PostProcessText | Bool |
| LoadableAssetGroup | Reference |
| AllowResize | Bool |
| ResizeAnchor | enum u32 |
| TextStyle | Reference |
| AlignmentX | u32 |
| FlipWhenRTL | Bool |
| AlignmentY | u32 |
| LineSpacing | f32 |
| LetterSpacing | f32 |
| RelativeOffsetY | f32 |
| AbsoluteOffsetY | f32 |
| TextPlane | Vector2 |
| HorizontalOverflow | u32 |
| HorizontalSizing | u32 |
| VerticalOverflow | u32 |
| VerticalSizing | u32 |
| MaxCharCountPerLine | f32 |
| MaxLineCount | f32 |
| DisplayedOffset | Vector3 |
| DisplayedSize | Vector2 |
| BaselineY | f32 |
| ActiveAreaType | u32 |

`TextSizingFactor` is marked transient in the descriptor and is not serialized
in the shipped Label records. All four widget classes are now re-serialized
from parsed fields rather than copied.

### Group templates

Scene and container assets can carry `Groups` in the source JSON. Each
`GroupTemplate` object has a `WidgetInstances` array and may contain nested
`Groups`. The baked tail stores those widget records with the same prefix and
class-specific layout as root widgets, but outside the root `WidgetInstances`
array.

`Asset.group_widgets` resolves them from the source JSON `Groups` entry by
ObjectID and class CRC, then parses them with the normal widget parser. `list`
prints them with a `[group]` prefix, and `patch`/`rule` accept their names.
Only prefix edits are applied when encoding a group widget; its class-specific
tail is preserved byte-for-byte.

### Enums

The value tables below come from `Object.Enums` in the shipped format
descriptor and agree with the extracted scene widgets' source JSON where those
widgets use them. `AspectRatio_Height` has no shipped-scene usage; its value is
descriptor-only.

`AnchorPoint` (`AnchorPointLocation_*`):

| Value | Name |
|---:|---|
| 0 | TopLeft |
| 1 | TopCenter |
| 2 | TopRight |
| 3 | CenterLeft |
| 4 | CenterCenter |
| 5 | CenterRight |
| 6 | BottomLeft |
| 7 | BottomCenter |
| 8 | BottomRight |

`LayoutMetrics_*`:

| Value | Name |
|---:|---|
| 0 | Proportional |
| 1 | Fixed |
| 2 | FixedToParent |

`AspectRatio_*`:

| Value | Name |
|---:|---|
| 0 | None |
| 1 | Smallest |
| 2 | Width |
| 3 | Height |

`BlendingMode`: Normal=0, Inherited=1, Additive=2, Multiply=3, Screen=4,
Lighten=5, Darken=6, LinearBurn=7, LinearDodge=8, Overlay=9, HardLight=10,
SoftLight=11, ColorBurn=12, ColorDodge=13, DoNotWrite=14, None=15.

`MaskMode`: None=0, Inclusive=1, BeginInclusive=3, EndInclusive=5,
MiddleInclusive=7.

`ImageWidgetInstance::InstanceTextureFiltering`: Nearest=0, Bilinear=1,
Trilinear=2, Inherited=3.

`ImageWidgetInstance::TextureAddressingMode`: ClampToBorder=0, ClampToEdge=1,
Repeat=2.

`ImageWidgetInstance::DynamicImageSizing`: PreserveScale=0, PreserveSize=1.

`ImageWidgetInstance::FillMode`: Stretch=0, KeepAspectRatio=1, Cover=2.

`LabelWidgetInstance::ResizeAnchor`: TextBounds=0, InitialBaseline=1.

The descriptor is `phoenix/formatdescriptors/25.5.1.json`; 25.5.0 has the same
enums and classes but lacks the font-only `MaxBandCount` property.
`tools/verify_phoenix.py` compares the tool's tables against that descriptor so
a missing or wrong entry fails the corpus check.

### Format descriptor

`phoenix/formatdescriptors/` ships 24 schema snapshots from 5.4.2 to 25.5.1.
Each is a Phoenix `FormatDescriptor` graph with classes, base classes, ordered
properties, property type descriptions, and per-property `IsToolOnly` /
`IsTransient` flags. It is an authoring/serializer schema, not byte offsets:
the descriptor has no field offsets or presence masks. Its `ObjectID` GUIDs are
per-file and are not the 16-byte class id in the tail type table.

For the four widget classes, removing `IsToolOnly` properties and all
`IsTransient` fields except the serialized `ActivateLayer` and `NameCrc`
reproduces the observed mask bit counts exactly (31/29/38/56). The descriptor
is therefore the source of truth for field names and types, while the baked
bytes are the source of truth for order and offsets.

Older descriptor versions are historical (151 classes/22 enums at 5.x, 175/29
at 24.0+). Only 25.5.x matches this build's `19 05` tail version.

The installed rules use `AspectRatio_Height`; `Smallest` and `None` are not
verified in-game here. `Width` is the shipped default on these widgets.

## Nested widget values

`ColorType` has the compiled order `[Name (absent), ColorPaletteAsset,
ReferencedColor, Color]`; the observed mask is `04` / `70`:

```
02 00 c1 96 d3 33 04 70
      ^^^^^^^^^^ CRC32("ColorType")
00                 null palette reference
00 00 00 00        ReferencedColor = 0
02 00 ed 67 97 a7 04 70 ff ff ff
      ^^^^^^^^^^ CRC32("Color")   R G B
```

`PropertyValue` has the order `[Name (absent), PropertyIdPath, Value]`:

```
02 00 e4 f3 f5 2d 03 60
      ^^^^^^^^^^ CRC32("PropertyValue")
02                         PropertyIdPath length
62 55 5e 72 43 06 2e 75    two u32 path entries
00 12 00 00 00 3f ...      AnyValue: kind 00, type 12 (Vector3), 3 floats
```

`ComponentInstance` has the order `[Name (absent), UniqueId,
ComponentTemplate, PropertyName]`:

```
02 00 26 81 a1 51 04 70
      ^^^^^^^^^^ CRC32("ComponentInstance")
62 55 5e 72                UniqueId
01 7b 2f f1 84 <GUID16>    ComponentTemplate reference
09 01 "PropPivot"          PropertyName, 9 bytes, flags 1
```

`EffectInstance` has bitCount 5 and mask `78`; its serialized order is
`[UniqueId, EffectTemplate, PhoenixDebugName, Images]`:

```
02 00 01 37 a0 15 05 78
      ^^^^^^^^^^ CRC32("EffectInstance")
04 6c 92 47                UniqueId
01 5c 99 f0 c0 <GUID16>    EffectTemplate reference
00                         PhoenixDebugName (empty string)
01 01 0d ec 2c 23 <GUID16> Images: count 1, then one ImageAsset reference
```

The `Effects` array is a `u8` count followed by that many `EffectInstance`
records. It appears in 97 Image and 2 Label widgets in the extracted corpus.

### AnyValue type codes

The `Value` inside a `PropertyValue` is `u8 kind` (always `00` observed) plus
`u8 type`:

| Code | Type | Payload |
|---:|---|---|
| `00` | Unknown | none |
| `01` | Bool | u8 |
| `07` | S32 | i32 |
| `08` | U32 | u32 |
| `10` | Float | f32 |
| `11` | Vector2 | 2 × f32 |
| `12` | Vector3 | 3 × f32 |
| `13` | Vector4 | 4 × f32 |
| `17` | String | length-prefixed string |
| `19` | ObjectID | GUID16 |
| `40` | ColorType | concrete class CRC, then a `ColorType` object |

## EnumAsset body

`EnumAsset` is a root object (magic `PHXEN`). Its presence mask has four bits:

| Bit | Field | Encoding | Observed |
|---:|---|---|---|
| 0 | Name | String | Always absent |
| 1 | AssetType | enum u32 | 17 (`AssetType_Enum`) on all 48 |
| 2 | EnumEntries | `EnumEntry[]` | 286 entries total |
| 3 | ConversionRules | `ConversionRule[]` | 42 rules total |

`EnumEntry` has two bits:

| Bit | Field | Encoding | Observed |
|---:|---|---|---|
| 0 | Name | String | Always absent |
| 1 | UniqueId | u32 | Present |

`ConversionRule` has five bits:

| Bit | Field | Encoding | Observed |
|---:|---|---|---|
| 0 | RuleName | String | Always absent |
| 1 | RuleId | u32 | Present |
| 2 | ConversionValueType | enum u32 (`CustomPropertyType`) | Present |
| 3 | ConversionValues | `ConversionValue[]` | Present |
| 4 | TargetEnum | Reference | Present when used |

`ConversionValue` has three bits:

| Bit | Field | Encoding | Observed |
|---:|---|---|---|
| 0 | (unmodeled) | — | Always absent |
| 1 | EnumEntryUniqueId | u32 | Present |
| 2 | Value | AnyValue | Present |

All four nested object types use the `02 00` marker and the usual
class-CRC/bitCount/mask header.

Key consequence: **the baked `EnumAsset` stores numeric IDs, not readable
entry names.** `EnumAsset.Name`, `EnumEntry.Name`, and
`ConversionRule.RuleName` are tool-only and absent from all 48 shipped
assets. The readable names live in the `.pnxenum` sidecar (`myName`) and the
SDPX source JSON (`EntryName`); the sidecar pairs each name with its
`myUniqueId`, so the mapping is exact without guessing.

`AspectRatio` is not shipped as an `EnumAsset`; it is a class enum in the
format descriptor. The nearest shipped enum assets are `AlignmentY`
(Top/Center/Baseline/Bottom) and `TextBoxSizing`
(TextPlane/DisplayedContent/Largest/Smallest), used as the first decode tests.

## Locating widgets without source JSON

Scan for a GUID immediately followed by a known widget class CRC, then check
that the bytes after the CRC are a plausible bitCount and mask for that class.
References place the CRC before the GUID, so this ordering is unambiguous.

With source JSON available, the faster route is to take each
`WidgetInstances[].Object.ObjectID`, search the tail for its GUID, and require
the class CRC at `+16`. This is what `phoenix.Asset.load` does.

## Editing HUD widgets

Scale is 12 bytes at `valuesOffset + 28`. AspectRatio is a `u32` at
`valuesOffset + 61`. The object header starts at `recordOffset` (GUID16,
class CRC32, bit count, presence mask); `valuesOffset` is 25 bytes later for
these container widgets.

For an in-place rule on a decompressed SDPX page, the absolute file offset is:

```
20 + jsonSize + tailOffset
```

where `tailOffset` is `valuesOffset + fieldOffset` for a value, or
`recordOffset` for the start of a full record anchor.

Example from `PHS_HUD_OnboardingPrompt` (asset
`dc816b5f-c424-4f05-a38f-489047fcc5c9.pnxgamedata`):

```
jsonSize     = 121317
recordOffset = 1493   (0x5d5)
valuesOffset = 1518   (0x5ee)
AspectRatio  = 0x5ee + 61 = 0x62b, absolute 0x1e024
Scale        = 0x5ee + 28 = 0x60a
```

The generated 90-byte aspect rule anchor starts at `recordOffset` (absolute
0x1dfce) and ends after AspectRatio. The earlier 40-byte transform form started
at `valuesOffset` (absolute 0x1dfe7) and covered Position through Scale.
Subtract the decompressed page start (`0x10000` for page 2 of this asset) to
get the page offset. The generic-prompt scale rule uses the record anchor
through Scale, also starting at `recordOffset`.

Changing `AspectRatio_Width` (2) to `AspectRatio_Smallest` (1) or
`AspectRatio_Height` (3) writes one byte, `02 -> 01` or `02 -> 03`, and nothing
else. The move and Murphy onboarding rules use this enum-level edit and leave
Scale at 1.0. The generic button prompt intentionally uses the static 0.5 Scale
edit instead: changing its AspectRatio moved its bounding box and broke the
dragon-boss sequence. See [`sequence_breaks.md`](sequence_breaks.md).

The library emits the Scale edit in place:

```python
import sys

sys.path.insert(0, "tools")
from phoenix import Asset

asset = Asset.load("dc816b5f-c424-4f05-a38f-489047fcc5c9.pnxgamedata")
asset.patch("OnboardingGenericPrompt", scale=[0.5, 0.5, 1.0])
asset.save("patched.pnxgamedata")
```

## Verification

Run `tools/verify_phoenix.py` against an extracted tree; the checks and
expected counts are listed in `phoenix_coverage.md`. Besides byte-identical
re-encoding, it checks decoded fields against the source JSON and that a
one-field edit changes only that field's bytes and decodes back.

## Unknowns

- The common `ce f4 b1 ba f0 1c` bytes and the derivation of the type table's
  16-byte class id.
- Scene-level array glue between widget records. Widget elements are preceded
  by bytes such as `01 eb 13 88 16 02 02`; `0x168813eb` is not CRC32 of a known
  class or property name.
- The `ColorType` AnyValue payload layout beyond its first object.
- Full JSON-to-binary synthesis from the game's authoring JSON. The encoder
  rebuilds in-scope objects and preserves the opaque header, root bodies, and
  scene glue; it does not reproduce the baker for arbitrary source JSON.

Opaque families that are preserved but not modeled (root bodies, binders,
converters, animations, fonts) are listed in `phoenix_coverage.md`.

## Tooling

The format library is the `phoenix` package in `tools/phoenix/`; add `tools/`
to `sys.path` and `from phoenix import Asset`. The command-line entry points
stay in `tools/`:

```
tools/phoenix_graph.py list <asset>
tools/phoenix_graph.py dump <asset> [-o model.json]
tools/phoenix_graph.py patch <asset> --widget NAME --aspect-ratio Height -o out
tools/phoenix_graph.py rule <asset> --widget NAME --aspect-ratio Height
tools/phoenix_graph.py roundtrip <asset>
tools/verify_phoenix.py [--assets RAYMAN_EXTRACT/assets] [--limit N]
```

The `rule` command emits a same-length asset patch `.rule` whose anchor covers
the ObjectID, class CRC, presence mask, transform, and layout enums. That makes
the match unique without hardcoding file offsets.

The library uses only the Python standard library.
