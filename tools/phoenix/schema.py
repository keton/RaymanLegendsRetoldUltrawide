"""Phoenix format identifiers, constants, and primitive stream I/O.

The tables here mirror the game's format descriptor: class CRCs, enum
codomains, fixed layout offsets, and the little-endian reader/writer.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Any, Dict, List, Tuple

# --------------------------------------------------------------------------
# Identifiers
# --------------------------------------------------------------------------

MAGIC_TYPES = {
    b"PHXSC": "SceneTemplate",
    b"PHXWI": "ContainerWidgetTemplate",
    b"PHXGO": "GameObjectTemplate",
    b"PHXIM": "ImageAsset",
    b"PHXEN": "EnumAsset",
    b"PHXCP": "ComponentTemplate",
    b"PHXCS": "FontCharacterSetAsset",
    b"PHXFT": "FontAsset",
    b"PHXTS": "TextStyleAsset",
    b"PHXPA": "ColorPaletteAsset",
    b"PHXEF": "EffectTemplate",
    b"PHXEC": "FallbackFontGroup",
    b"PHXFF": "FallbackFontAsset",
    b"PHXLF": "LocalizedFontAsset",
    b"PHXBE": "WidgetTypeTemplate",
    b"PHXFD": "FontDescriptorAsset",
}

# The baked graph identifies classes by CRC32 of the class name.
WIDGET_CLASSES = (
    "WidgetInstance",
    "ContainerWidgetInstance",
    "GroupInstance",
    "ImageWidgetInstance",
    "LabelWidgetInstance",
)
FULL_RECORD_SHAPES = {
    "ContainerWidgetInstance": (31, bytes.fromhex("7ffffffe")),
    "GroupInstance": (29, bytes.fromhex("7ffffff8")),
    "ImageWidgetInstance": (38, bytes.fromhex("7ffffffffc")),
    "LabelWidgetInstance": (56, bytes.fromhex("7fffffffffffff")),
}
FULL_RECORD_CLASSES = set(FULL_RECORD_SHAPES)

# Confirmed enum codomains (serialized as little-endian u32).
ANCHOR_POINT = {
    "TopLeft": 0,
    "TopCenter": 1,
    "TopRight": 2,
    "CenterLeft": 3,
    "CenterCenter": 4,
    "CenterRight": 5,
    "BottomLeft": 6,
    "BottomCenter": 7,
    "BottomRight": 8,
}
LAYOUT_METRICS = {"Proportional": 0, "Fixed": 1, "FixedToParent": 2}
ASPECT_RATIO = {"None": 0, "Smallest": 1, "Width": 2, "Height": 3}
BLENDING_MODE = {
    "Normal": 0,
    "Inherited": 1,
    "Additive": 2,
    "Multiply": 3,
    "Screen": 4,
    "Lighten": 5,
    "Darken": 6,
    "LinearBurn": 7,
    "LinearDodge": 8,
    "Overlay": 9,
    "HardLight": 10,
    "SoftLight": 11,
    "ColorBurn": 12,
    "ColorDodge": 13,
    "DoNotWrite": 14,
    "None": 15,
}
MASK_MODE = {
    "None": 0,
    "Inclusive": 1,
    "BeginInclusive": 3,
    "EndInclusive": 5,
    "MiddleInclusive": 7,
}
IMAGE_TEXTURE_FILTERING = {
    "Nearest": 0,
    "Bilinear": 1,
    "Trilinear": 2,
    "Inherited": 3,
}
IMAGE_TEXTURE_ADDRESSING = {
    "ClampToBorder": 0,
    "ClampToEdge": 1,
    "Repeat": 2,
}
IMAGE_DYNAMIC_IMAGE_SIZING = {
    "PreserveScale": 0,
    "PreserveSize": 1,
}
IMAGE_FILL_MODE = {
    "Stretch": 0,
    "KeepAspectRatio": 1,
    "Cover": 2,
}
LABEL_RESIZE_ANCHOR = {
    "TextBounds": 0,
    "InitialBaseline": 1,
}
ASSET_TYPE = {
    "Scene": 0,
    "Widget": 1,
    "Image": 2,
    "Video": 4,
    "Font": 5,
    "TextStyle": 6,
    "GameObject": 7,
    "Invalid": 10,
    "WidgetType": 11,
    "LocalizedFont": 12,
    "ImageAtlas": 13,
    "FontCharacterSet": 14,
    "FontDescriptor": 15,
    "Effect": 16,
    "Enum": 17,
    "Component": 18,
    "ColorPalette": 19,
    "LoadableAssetGroup": 20,
    "VectorShape": 21,
    "FallbackFontGroup": 22,
    "Group": 23,
    "FallbackFont": 24,
}
CUSTOM_PROPERTY_TYPE = {
    "Boolean": 0,
    "Int32": 1,
    "UInt32": 2,
    "Float32": 3,
    "String": 4,
    "Vector2": 5,
    "Vector3": 6,
    "Object": 8,
    "Event": 9,
    "Action": 10,
    "WidgetSibling": 11,
    "Array": 12,
    "LocalizationId": 13,
    "Vector4": 14,
    "Unknown": 15,
    "AnyGameObject": 16,
    "Enum": 17,
    "Color": 18,
    "ObjectReference": 19,
    "Undefined": 20,
    "Guid": 21,
    "Spacing": 22,
    "WidgetChild": 23,
    "Image": 24,
    "AnyEnum": 25,
}

# Descriptor `EnumName` keys; verify_phoenix.py checks every table here.
ENUMS = {
    "AnchorPointLocation": ANCHOR_POINT,
    "LayoutMetrics": LAYOUT_METRICS,
    "AspectRatio": ASPECT_RATIO,
    "BlendingMode": BLENDING_MODE,
    "MaskMode": MASK_MODE,
    "ImageWidgetInstance::InstanceTextureFiltering": IMAGE_TEXTURE_FILTERING,
    "ImageWidgetInstance::TextureAddressingMode": IMAGE_TEXTURE_ADDRESSING,
    "ImageWidgetInstance::DynamicImageSizing": IMAGE_DYNAMIC_IMAGE_SIZING,
    "ImageWidgetInstance::FillMode": IMAGE_FILL_MODE,
    "LabelWidgetInstance::ResizeAnchor": LABEL_RESIZE_ANCHOR,
    "AssetType": ASSET_TYPE,
    "CustomPropertyType": CUSTOM_PROPERTY_TYPE,
}

ANY_VALUE_TYPES = {
    0x00: "Unknown",
    0x01: "Bool",
    0x07: "S32",
    0x08: "U32",
    0x10: "Float",
    0x11: "Vector2",
    0x12: "Vector3",
    0x13: "Vector4",
    0x17: "String",
    0x19: "ObjectID",
    0x40: "ColorType",
}

# Fixed prefix offsets relative to the start of the widget value stream.
OFF_POSITION = 0
OFF_PIVOT = 12
OFF_ROTATION = 24
OFF_SCALE = 28
OFF_CONSIDER_SIZE = 40
OFF_ANCHOR = 41
OFF_XREP = 45
OFF_YREP = 49
OFF_WRES = 53
OFF_HRES = 57
OFF_ASPECT = 61

# The baked tail starts with magic + version bytes, then a type table at +16.
TYPE_TABLE_OFFSET = 16

# Decompressed SDPX pages are at most 64 KiB; a .rule anchor must fit one page.
# shortcut: 65536 matches the observed loader chunking; raise it if the game changes.
PAGE_SIZE = 65536


def rule_fits_page(record_offset: int, anchor_end: int, base: int) -> bool:
    """True when a rule anchor stays inside one decompressed page."""
    return (base + record_offset) // PAGE_SIZE == (base + anchor_end - 1) // PAGE_SIZE


def crc32_name(name: str) -> int:
    """Snowdrop class/property identifier: standard CRC32 of the name."""
    return zlib.crc32(name.encode("utf-8"))


# Type-table names the tool can resolve without the game's format descriptor.
TYPE_CLASS_NAMES = {
    crc32_name(name): name
    for name in (
        *MAGIC_TYPES.values(),
        *WIDGET_CLASSES,
        "ColorType",
        "Color",
        "PropertyValue",
        "ComponentInstance",
        "EffectInstance",
        "PropertyId",
        "PropertyContainer",
        "ConstantPropertyContainer",
        "CustomPropertyContainer",
        "DataProviderId",
        "DataProviderContainer",
        "CustomPropertyInstance",
        "DataBinderInstance",
        "AnimationInstance",
        "TrackInstance",
        "Float32TrackInstance",
        "UInt32TrackInstance",
        "Vector2TrackInstance",
        "Vector3TrackInstance",
        "Vector4TrackInstance",
        "ColorTrackInstance",
        "BooleanTrackInstance",
        "StringTrackInstance",
        "EnumTrackInstance",
        "EventTrackInstance",
        "ActionTrackInstance",
        "EventActionTrackInstance",
        "TrackKey",
        "FloatKey",
        "UInt32Key",
        "Vector2Key",
        "Vector3Key",
        "Vector4Key",
        "ColorKey",
        "BooleanKey",
        "StringKey",
        "EnumEntry",
        "ConversionRule",
        "ConversionValue",
        "EnumBindingInfo",
    )
}


def enum_name(table: Dict[str, int], value: int) -> str:
    for name, number in table.items():
        if number == value:
            return name
    return str(value)


def enum_value(table: Dict[str, int], value: Any) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        key = value.split("_")[-1] if "_" in value else value
        if key in table:
            return table[key]
        if value in table:
            return table[value]
    raise ValueError(f"unknown enum value {value!r}; expected one of {sorted(table)}")


# --------------------------------------------------------------------------
# Low-level reader/writer
# --------------------------------------------------------------------------


class PhoenixError(ValueError):
    pass


class Reader:
    __slots__ = ("data", "pos")

    def __init__(self, data: bytes, pos: int = 0):
        self.data = data
        self.pos = pos

    def u8(self) -> int:
        value = self.data[self.pos]
        self.pos += 1
        return value

    def u32(self) -> int:
        value = struct.unpack_from("<I", self.data, self.pos)[0]
        self.pos += 4
        return value

    def i32(self) -> int:
        value = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return value

    def f32(self) -> float:
        value = struct.unpack_from("<f", self.data, self.pos)[0]
        self.pos += 4
        return value

    def floats(self, count: int) -> List[float]:
        value = list(struct.unpack_from("<%df" % count, self.data, self.pos))
        self.pos += 4 * count
        return value

    def guid(self) -> bytes:
        value = self.data[self.pos : self.pos + 16]
        if len(value) != 16:
            raise PhoenixError(f"truncated GUID at {self.pos:#x}")
        self.pos += 16
        return value

    def varint(self) -> int:
        value = 0
        shift = 0
        while True:
            byte = self.u8()
            value |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return value
            shift += 7
            if shift > 35:
                raise PhoenixError(f"oversized varint at {self.pos:#x}")

    def string(self) -> Tuple[str, int]:
        length = self.varint()
        if length == 0:
            return "", 0
        flags = self.u8()
        raw = self.data[self.pos : self.pos + length]
        if len(raw) != length:
            raise PhoenixError(f"truncated string at {self.pos:#x}")
        self.pos += length
        return raw.decode("utf-8", "replace"), flags

    def take(self, count: int) -> bytes:
        value = self.data[self.pos : self.pos + count]
        if len(value) != count:
            raise PhoenixError(f"truncated {count}-byte field at {self.pos:#x}")
        self.pos += count
        return value


@dataclass
class TypeTableEntry:
    class_crc: int
    type_id: bytes
    instance_count: int
    class_name: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "class_crc": self.class_crc,
            "class_name": self.class_name,
            "type_id": self.type_id.hex(),
            "instance_count": self.instance_count,
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "TypeTableEntry":
        return cls(
            int(value["class_crc"]),
            bytes.fromhex(value["type_id"]),
            int(value["instance_count"]),
            value.get("class_name", ""),
        )


def parse_type_table(tail: bytes) -> List[TypeTableEntry]:
    """Parse the tail header's type table: count, then CRC32 + 16-byte id + varint count."""
    if len(tail) <= TYPE_TABLE_OFFSET:
        return []
    r = Reader(tail, TYPE_TABLE_OFFSET)
    count = r.u8()
    entries: List[TypeTableEntry] = []
    for _ in range(count):
        if r.pos + 20 > len(tail):
            raise PhoenixError(f"truncated type table at {r.pos:#x}")
        class_crc = r.u32()
        type_id = r.guid()
        instance_count = r.varint()
        entries.append(
            TypeTableEntry(
                class_crc,
                type_id,
                instance_count,
                TYPE_CLASS_NAMES.get(class_crc, ""),
            )
        )
    return entries


class Writer:
    __slots__ = ("parts",)

    def __init__(self):
        self.parts: List[bytes] = []

    def raw(self, value: bytes) -> "Writer":
        self.parts.append(bytes(value))
        return self

    def u8(self, value: int) -> "Writer":
        self.parts.append(bytes([value & 0xFF]))
        return self

    def u32(self, value: int) -> "Writer":
        self.parts.append(struct.pack("<I", value))
        return self

    def i32(self, value: int) -> "Writer":
        self.parts.append(struct.pack("<i", value))
        return self

    def f32(self, value: float) -> "Writer":
        self.parts.append(struct.pack("<f", value))
        return self

    def floats(self, values: List[float]) -> "Writer":
        self.parts.append(struct.pack("<%df" % len(values), *values))
        return self

    def varint(self, value: int) -> "Writer":
        while True:
            byte = value & 0x7F
            value >>= 7
            if value:
                self.parts.append(bytes([byte | 0x80]))
            else:
                self.parts.append(bytes([byte]))
                return self

    def string(self, value: str, flags: int = 1) -> "Writer":
        raw = value.encode("utf-8")
        self.varint(len(raw))
        if raw:
            self.parts.append(bytes([flags]))
            self.parts.append(raw)
        return self

    def bytes(self) -> bytes:
        return b"".join(self.parts)

