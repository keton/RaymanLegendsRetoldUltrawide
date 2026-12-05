# Phoenix baked graph format (SDPX / PHX*)

Status: reconstructed from the retail Rayman Legends Retold build and verified
against all 1,145 extracted `.pnxgamedata` assets. The tooling is
`tools/phoenix_graph.py`; the corpus check is `tools/verify_phoenix.py`. For
the rule-creation workflow, see `rule_workflow.md`.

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

With `flags = 0` there is no source JSON; the observed assets are large
`PHXFD` graphs whose two payload sections are both binary. Their bytes are
preserved verbatim.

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
`0x7f8`. The installed rules use the record offsets. `.fruit` manifests map
asset names and GUIDs to these baked paths.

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
| `PHXFD` | format-descriptor graph (binary-only) |

All observed tails share these eleven bytes at offsets 5..15:

```
19 05 01 09 01   ce f4 b1 ba f0 1c
```

`19 05` matches the reported 25.5 data version used by the scene JSON. Offset
16 is a small varying byte (4..51 observed) followed by a type table whose
entries begin with class CRCs. The type table and header are not decoded here.
They are treated as opaque scaffolding: the root object is located by
`GUID + class CRC`, and the header is preserved byte-for-byte.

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
| after | Effects | array count |
| after | Components | `ComponentInstance[]` |
| after | NameCrc | u32 = CRC32(Name) |
| after | Name | String |
| after | ZIndex | u32 |
| after | IsStatic | Bool |

`ContainerWidgetInstance` then writes `Template` (ref), `WidgetType` (ref),
`CurrentGameObject` (ref), and `CurrentEnumValue` (u32).
`GroupInstance` writes a single `GroupTemplate` ref instead.

`ImageWidgetInstance` and `LabelWidgetInstance` use the same prefix; their
class-specific tail fields are not decoded yet. Prefix edits still work.

### Enums

The value tables below come from `Object.Enums` in the shipped format
descriptor and agree with the 291 scene widgets' source JSON where those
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

The descriptor is `phoenix/formatdescriptors/25.5.0.json`; its enum
dictionaries are identical in 25.5.1. `tools/verify_phoenix.py` compares the
tool's tables against that descriptor so a missing or wrong entry fails the
corpus check.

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

## Locating widgets without source JSON

Scan for a GUID immediately followed by a known widget class CRC, then check
that the bytes after the CRC are a plausible bitCount and mask for that class.
References place the CRC before the GUID, so this ordering is unambiguous.

With source JSON available, the faster route is to take each
`WidgetInstances[].Object.ObjectID`, search the tail for its GUID, and require
the class CRC at `+16`. This is what `phoenix_graph.Asset.load` does.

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

The generated 90-byte rule anchor starts at `recordOffset` (absolute 0x1dfce)
and ends after AspectRatio. The earlier 40-byte transform form started at
`valuesOffset` (absolute 0x1dfe7) and covered Position through Scale. Subtract
the decompressed page start (`0x10000` for page 2 of this asset) to get the page
offset.

Changing `AspectRatio_Width` (2) to `AspectRatio_Smallest` (1) or
`AspectRatio_Height` (3) writes one byte, `02 -> 01` or `02 -> 03`, and nothing
else. The installed rules use this enum-level edit and leave Scale at 1.0; the
earlier static 0.5 Scale workaround is no longer installed.

The library emits the same edit in place:

```python
from phoenix_graph import Asset

asset = Asset.load("dc816b5f-c424-4f05-a38f-489047fcc5c9.pnxgamedata")
asset.patch("OnboardingGenericPrompt", aspect_ratio="Height")
asset.save("patched.pnxgamedata")
```

## Verification

`tools/verify_phoenix.py` checks the extracted corpus:

- 1,145 / 1,145 assets decode and re-encode byte-identically.
- 1,583 widgets decoded across all asset types.
- 965 full Container/Group records re-serialized from their parsed fields
  (not copied) and compared byte-for-byte.
- 621 JSON-model round-trips through `to_dict` / `from_dict` / `encode`.
- Every widget's Position, Pivot, Rotation, Scale, layout enums, AlphaTint,
  and Visible flag match the source JSON.
- A one-field AspectRatio edit changes only its four-byte field, and the edited
  asset decodes back to the new value.

No widget record was skipped on the extracted corpus.

## Unknowns

- The header type table (offset 16 onward) and the exact role of the common
  `ce f4 b1 ba f0 1c` bytes.
- Scene-level array glue between widget records. Widget elements are preceded
  by bytes such as `01 eb 13 88 16 02 02`; `0x168813eb` is not CRC32 of a known
  class or property name.
- Full `ImageWidgetInstance` and `LabelWidgetInstance` tail fields.
- `Effects` element structure.
- The `ColorType` AnyValue payload layout beyond its first object.
- Full JSON-to-binary synthesis from the game's authoring JSON. The current
  encoder rebuilds widget records and preserves the opaque header and scene
  glue; it does not reproduce the baker for arbitrary source JSON.

## Tooling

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

The module uses only the Python standard library.
