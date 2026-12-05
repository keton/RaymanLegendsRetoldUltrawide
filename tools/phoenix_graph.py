#!/usr/bin/env python3
"""Reader/writer for Snowdrop Phoenix baked game data (``.pnxgamedata``).

The extraction pipeline stores these assets as SDPX containers: a 20-byte
header, the original pretty-printed source JSON, and a baked ``PHX*`` graph.
Retail builds load the graph, not the JSON.

This module models the baked scene graph far enough to locate arbitrary
``WidgetInstance`` subclasses and to read/write their transform and layout
fields.  Container/Group widget records are decoded and re-encoded in full and
verified byte-identical on the shipped corpus (see ``verify_phoenix.py``).

No third-party dependencies.
"""

from __future__ import annotations

import argparse
import base64
import json
import struct
import sys
import uuid
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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
    b"PHXFD": "FormatDescriptor",
}

# The baked graph identifies classes by CRC32 of the class name.
WIDGET_CLASSES = (
    "WidgetInstance",
    "ContainerWidgetInstance",
    "GroupInstance",
    "ImageWidgetInstance",
    "LabelWidgetInstance",
)
FULL_RECORD_CLASSES = {"ContainerWidgetInstance", "GroupInstance"}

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

ENUMS = {
    "AnchorPoint": ANCHOR_POINT,
    "LayoutMetrics": LAYOUT_METRICS,
    "AspectRatio": ASPECT_RATIO,
    "BlendingMode": BLENDING_MODE,
    "MaskMode": MASK_MODE,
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

# Decompressed SDPX pages are at most 64 KiB; a .rule anchor must fit one page.
# shortcut: 65536 matches the observed loader chunking; raise it if the game changes.
PAGE_SIZE = 65536


def rule_fits_page(record_offset: int, anchor_end: int, base: int) -> bool:
    """True when a rule anchor stays inside one decompressed page."""
    return (base + record_offset) // PAGE_SIZE == (base + anchor_end - 1) // PAGE_SIZE


def crc32_name(name: str) -> int:
    """Snowdrop class/property identifier: standard CRC32 of the name."""
    return zlib.crc32(name.encode("utf-8"))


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


# --------------------------------------------------------------------------
# Nested Phoenix values
# --------------------------------------------------------------------------


def read_object_header(r: Reader) -> Tuple[int, int, bytes]:
    marker = r.take(2)
    if marker != b"\x02\x00":
        raise PhoenixError(f"expected nested object marker at {r.pos - 2:#x}, got {marker.hex()}")
    class_crc = r.u32()
    bit_count = r.u8()
    mask_len = (bit_count + 7) // 8
    return class_crc, bit_count, r.take(mask_len)


def mask_bits(bit_count: int, mask: bytes) -> List[int]:
    return [(mask[i // 8] >> (7 - i % 8)) & 1 for i in range(bit_count)]


def read_ref(r: Reader) -> Tuple[int, int, Optional[bytes]]:
    present = r.u8()
    if not present:
        return 0, 0, None
    return present, r.u32(), r.guid()


def write_ref(w: Writer, ref: Tuple[int, int, Optional[bytes]]) -> None:
    present, class_crc, guid = ref
    w.u8(present)
    if present:
        w.u32(class_crc).raw(guid or b"\0" * 16)


def read_color(r: Reader) -> Dict[str, Any]:
    class_crc, bit_count, mask = read_object_header(r)
    bits = mask_bits(bit_count, mask)
    rgb = [r.u8() for _ in range(3)]
    return {"class_crc": class_crc, "bit_count": bit_count, "mask": mask, "rgb": rgb, "bits": bits}


def write_color(w: Writer, color: Dict[str, Any]) -> None:
    w.raw(b"\x02\x00").u32(color["class_crc"]).u8(color["bit_count"]).raw(color["mask"])
    w.raw(bytes(color["rgb"]))


def read_color_type(r: Reader) -> Dict[str, Any]:
    class_crc, bit_count, mask = read_object_header(r)
    bits = mask_bits(bit_count, mask)
    ref = read_ref(r) if bits[1] else (0, 0, None)
    referenced = r.u32() if bits[2] else 0
    color = read_color(r) if bits[3] else None
    return {
        "class_crc": class_crc,
        "bit_count": bit_count,
        "mask": mask,
        "bits": bits,
        "palette_ref": ref,
        "referenced_color": referenced,
        "color": color,
    }


def write_color_type(w: Writer, value: Dict[str, Any]) -> None:
    w.raw(b"\x02\x00").u32(value["class_crc"]).u8(value["bit_count"]).raw(value["mask"])
    write_ref(w, value["palette_ref"])
    w.u32(value["referenced_color"])
    if value["color"] is not None:
        write_color(w, value["color"])


def read_any_value(r: Reader) -> Dict[str, Any]:
    kind = r.u8()
    type_code = r.u8()
    type_name = ANY_VALUE_TYPES.get(type_code)
    if type_name is None:
        raise PhoenixError(f"unhandled AnyValue type {type_code:#x} at {r.pos - 1:#x}")
    if type_name == "Unknown":
        value = None
    elif type_name == "Bool":
        value = bool(r.u8())
    elif type_name == "S32":
        value = r.i32()
    elif type_name == "U32":
        value = r.u32()
    elif type_name == "Float":
        value = r.f32()
    elif type_name == "Vector2":
        value = r.floats(2)
    elif type_name == "Vector3":
        value = r.floats(3)
    elif type_name == "Vector4":
        value = r.floats(4)
    elif type_name == "String":
        value, flags = r.string()
        return {"kind": kind, "type": type_name, "value": value, "flags": flags}
    elif type_name == "ObjectID":
        value = str(uuid.UUID(bytes_le=r.guid()))
    elif type_name == "ColorType":
        # Payload begins with the concrete class CRC, then the object body.
        concrete_crc = r.u32()
        value = {"class_crc": concrete_crc, "object": read_color_type(r)}
    else:  # pragma: no cover - guarded by the table above
        raise PhoenixError(f"unhandled AnyValue type {type_name}")
    return {"kind": kind, "type": type_name, "value": value}


def write_any_value(w: Writer, value: Dict[str, Any]) -> None:
    kind = value["kind"]
    type_name = value["type"]
    payload = value.get("value")
    w.u8(kind).u8(next(k for k, name in ANY_VALUE_TYPES.items() if name == type_name))
    if type_name == "Unknown":
        return
    if type_name == "Bool":
        w.u8(1 if payload else 0)
    elif type_name == "S32":
        w.i32(payload)
    elif type_name == "U32":
        w.u32(payload)
    elif type_name == "Float":
        w.f32(payload)
    elif type_name in ("Vector2", "Vector3", "Vector4"):
        w.floats(payload)
    elif type_name == "String":
        w.string(payload or "", value.get("flags", 1))
    elif type_name == "ObjectID":
        w.raw(uuid.UUID(payload).bytes_le if isinstance(payload, str) else payload)
    elif type_name == "ColorType":
        w.u32(payload["class_crc"])
        write_color_type(w, payload["object"])
    else:  # pragma: no cover
        raise PhoenixError(f"unhandled AnyValue type {type_name}")


def read_property_value(r: Reader) -> Dict[str, Any]:
    class_crc, bit_count, mask = read_object_header(r)
    bits = mask_bits(bit_count, mask)
    ids = None
    if bits[1]:
        count = r.u8()
        ids = [r.u32() for _ in range(count)]
    value = read_any_value(r) if bits[2] else None
    return {
        "class_crc": class_crc,
        "bit_count": bit_count,
        "mask": mask,
        "bits": bits,
        "ids": ids,
        "value": value,
    }


def write_property_value(w: Writer, value: Dict[str, Any]) -> None:
    w.raw(b"\x02\x00").u32(value["class_crc"]).u8(value["bit_count"]).raw(value["mask"])
    if value["ids"] is not None:
        w.u8(len(value["ids"]))
        for item in value["ids"]:
            w.u32(item)
    if value["value"] is not None:
        write_any_value(w, value["value"])


def read_component(r: Reader) -> Dict[str, Any]:
    class_crc, bit_count, mask = read_object_header(r)
    bits = mask_bits(bit_count, mask)
    unique_id = r.u32()
    template_ref = read_ref(r)
    name, flags = r.string()
    return {
        "class_crc": class_crc,
        "bit_count": bit_count,
        "mask": mask,
        "bits": bits,
        "unique_id": unique_id,
        "template_ref": template_ref,
        "name": name,
        "name_flags": flags,
    }


def write_component(w: Writer, value: Dict[str, Any]) -> None:
    w.raw(b"\x02\x00").u32(value["class_crc"]).u8(value["bit_count"]).raw(value["mask"])
    w.u32(value["unique_id"])
    write_ref(w, value["template_ref"])
    w.string(value["name"], value["name_flags"])


# --------------------------------------------------------------------------
# JSON conversion for the nested object model
# --------------------------------------------------------------------------


def _b64(value: Optional[bytes]) -> Optional[str]:
    return base64.b64encode(value).decode("ascii") if value is not None else None


def _unb64(value: Optional[str]) -> Optional[bytes]:
    return base64.b64decode(value) if value else None


def ref_to_json(ref: Tuple[int, int, Optional[bytes]]) -> Dict[str, Any]:
    present, class_crc, guid = ref
    return {"present": present, "class_crc": class_crc, "guid": _b64(guid)}


def ref_from_json(value: Dict[str, Any]) -> Tuple[int, int, Optional[bytes]]:
    return int(value.get("present", 0)), int(value.get("class_crc", 0)), _unb64(value.get("guid"))


def color_to_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "class_crc": value["class_crc"],
        "bit_count": value["bit_count"],
        "mask": value["mask"].hex(),
        "bits": value["bits"],
        "rgb": value["rgb"],
    }


def color_from_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "class_crc": int(value["class_crc"]),
        "bit_count": int(value["bit_count"]),
        "mask": bytes.fromhex(value["mask"]),
        "bits": value.get("bits", []),
        "rgb": list(value["rgb"]),
    }


def color_type_to_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "class_crc": value["class_crc"],
        "bit_count": value["bit_count"],
        "mask": value["mask"].hex(),
        "bits": value["bits"],
        "palette_ref": ref_to_json(value["palette_ref"]),
        "referenced_color": value["referenced_color"],
        "color": color_to_json(value["color"]) if value["color"] else None,
    }


def color_type_from_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "class_crc": int(value["class_crc"]),
        "bit_count": int(value["bit_count"]),
        "mask": bytes.fromhex(value["mask"]),
        "bits": value.get("bits", []),
        "palette_ref": ref_from_json(value["palette_ref"]),
        "referenced_color": int(value["referenced_color"]),
        "color": color_from_json(value["color"]) if value.get("color") else None,
    }


def any_value_to_json(value: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    result = dict(value)
    payload = value.get("value")
    if value["type"] == "ObjectID" and isinstance(payload, bytes):
        result["value"] = str(uuid.UUID(bytes_le=payload))
    elif value["type"] == "ColorType":
        result["value"] = {
            "class_crc": payload["class_crc"],
            "object": color_type_to_json(payload["object"]),
        }
    return result


def any_value_from_json(value: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if value is None:
        return None
    result = dict(value)
    payload = value.get("value")
    if value["type"] == "ObjectID" and result["value"] is not None:
        result["value"] = uuid.UUID(result["value"]).bytes_le
    elif value["type"] == "ColorType":
        result["value"] = {
            "class_crc": int(payload["class_crc"]),
            "object": color_type_from_json(payload["object"]),
        }
    return result


def property_value_to_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "class_crc": value["class_crc"],
        "bit_count": value["bit_count"],
        "mask": value["mask"].hex(),
        "bits": value["bits"],
        "ids": value["ids"],
        "value": any_value_to_json(value["value"]),
    }


def property_value_from_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "class_crc": int(value["class_crc"]),
        "bit_count": int(value["bit_count"]),
        "mask": bytes.fromhex(value["mask"]),
        "bits": value.get("bits", []),
        "ids": value.get("ids"),
        "value": any_value_from_json(value.get("value")),
    }


def component_to_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "class_crc": value["class_crc"],
        "bit_count": value["bit_count"],
        "mask": value["mask"].hex(),
        "bits": value["bits"],
        "unique_id": value["unique_id"],
        "template_ref": ref_to_json(value["template_ref"]),
        "name": value["name"],
        "name_flags": value["name_flags"],
    }


def component_from_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "class_crc": int(value["class_crc"]),
        "bit_count": int(value["bit_count"]),
        "mask": bytes.fromhex(value["mask"]),
        "bits": value.get("bits", []),
        "unique_id": int(value["unique_id"]),
        "template_ref": ref_from_json(value["template_ref"]),
        "name": value["name"],
        "name_flags": int(value.get("name_flags", 1)),
    }


# --------------------------------------------------------------------------
# Widget model
# --------------------------------------------------------------------------


@dataclass
class Widget:
    class_name: str
    object_id: str
    record_offset: int
    values_offset: int
    end_offset: int
    bit_count: int
    mask: bytes
    position: List[float]
    pivot: List[float]
    rotation: float
    scale: List[float]
    consider_size: bool
    anchor_point: int
    x_repositioning: int
    y_repositioning: int
    width_resizing: int
    height_resizing: int
    aspect_ratio: int
    color_tint: Dict[str, Any]
    alpha_tint: float
    blending_mode: int
    visible: bool
    masked: bool
    mask_mode: int
    activate_layer: bool
    name: str = ""
    name_flags: int = 1
    # Offsets for prefix-only classes.
    alpha_offset: int = 0
    blend_offset: int = 0
    visible_offset: int = 0
    masked_offset: int = 0
    maskmode_offset: int = 0
    activate_offset: int = 0
    parsed_full: bool = False
    # Full-record fields (Container/Group).
    property_values: List[Dict[str, Any]] = field(default_factory=list)
    components: List[Dict[str, Any]] = field(default_factory=list)
    game_object_ref: Tuple[int, int, Optional[bytes]] = (0, 0, None)
    enum_entry: int = 0
    effects_count: int = 0
    name_crc: int = 0
    z_index: int = 0
    is_static: bool = False
    template_ref: Tuple[int, int, Optional[bytes]] = (0, 0, None)
    widget_type_ref: Tuple[int, int, Optional[bytes]] = (0, 0, None)
    current_gameobject_ref: Tuple[int, int, Optional[bytes]] = (0, 0, None)
    current_enum_value: int = 0
    group_template_ref: Tuple[int, int, Optional[bytes]] = (0, 0, None)

    # -- convenience -----------------------------------------------------

    def set_scale(self, scale: Any) -> "Widget":
        if isinstance(scale, (int, float)):
            self.scale = [float(scale)] * 3
        else:
            values = [float(x) for x in scale]
            if len(values) == 1:
                values *= 3
            if len(values) != 3:
                raise ValueError("scale needs one or three numbers")
            self.scale = values
        return self

    def set_aspect_ratio(self, value: Any) -> "Widget":
        self.aspect_ratio = enum_value(ASPECT_RATIO, value)
        return self

    def set_anchor_point(self, value: Any) -> "Widget":
        self.anchor_point = enum_value(ANCHOR_POINT, value)
        return self

    def set_repositioning(self, x: Any = None, y: Any = None) -> "Widget":
        if x is not None:
            self.x_repositioning = enum_value(LAYOUT_METRICS, x)
        if y is not None:
            self.y_repositioning = enum_value(LAYOUT_METRICS, y)
        return self

    def set_resizing(self, width: Any = None, height: Any = None) -> "Widget":
        if width is not None:
            self.width_resizing = enum_value(LAYOUT_METRICS, width)
        if height is not None:
            self.height_resizing = enum_value(LAYOUT_METRICS, height)
        return self

    def set_alpha_tint(self, value: float) -> "Widget":
        self.alpha_tint = float(value)
        return self

    def set_visible(self, value: bool) -> "Widget":
        self.visible = bool(value)
        return self

    def to_dict(self) -> Dict[str, Any]:
        return {
            "class": self.class_name,
            "object_id": self.object_id,
            "name": self.name,
            "name_flags": self.name_flags,
            "record_offset": self.record_offset,
            "values_offset": self.values_offset,
            "end_offset": self.end_offset,
            "bit_count": self.bit_count,
            "mask": self.mask.hex(),
            "position": self.position,
            "pivot": self.pivot,
            "rotation": self.rotation,
            "scale": self.scale,
            "consider_size": self.consider_size,
            "anchor_point": enum_name(ANCHOR_POINT, self.anchor_point),
            "anchor_point_value": self.anchor_point,
            "x_repositioning": enum_name(LAYOUT_METRICS, self.x_repositioning),
            "x_repositioning_value": self.x_repositioning,
            "y_repositioning": enum_name(LAYOUT_METRICS, self.y_repositioning),
            "y_repositioning_value": self.y_repositioning,
            "width_resizing": enum_name(LAYOUT_METRICS, self.width_resizing),
            "width_resizing_value": self.width_resizing,
            "height_resizing": enum_name(LAYOUT_METRICS, self.height_resizing),
            "height_resizing_value": self.height_resizing,
            "aspect_ratio": enum_name(ASPECT_RATIO, self.aspect_ratio),
            "aspect_ratio_value": self.aspect_ratio,
            "color_tint": color_type_to_json(self.color_tint),
            "alpha_tint": self.alpha_tint,
            "blending_mode": enum_name(BLENDING_MODE, self.blending_mode),
            "blending_mode_value": self.blending_mode,
            "visible": self.visible,
            "masked": self.masked,
            "mask_mode": enum_name(MASK_MODE, self.mask_mode),
            "mask_mode_value": self.mask_mode,
            "activate_layer": self.activate_layer,
            "alpha_offset": self.alpha_offset,
            "blend_offset": self.blend_offset,
            "visible_offset": self.visible_offset,
            "masked_offset": self.masked_offset,
            "maskmode_offset": self.maskmode_offset,
            "activate_offset": self.activate_offset,
            "parsed_full": self.parsed_full,
            "property_values": [property_value_to_json(v) for v in self.property_values],
            "components": [component_to_json(v) for v in self.components],
            "game_object_ref": ref_to_json(self.game_object_ref),
            "enum_entry": self.enum_entry,
            "effects_count": self.effects_count,
            "name_crc": self.name_crc,
            "z_index": self.z_index,
            "is_static": self.is_static,
            "template_ref": ref_to_json(self.template_ref),
            "widget_type_ref": ref_to_json(self.widget_type_ref),
            "current_gameobject_ref": ref_to_json(self.current_gameobject_ref),
            "current_enum_value": self.current_enum_value,
            "group_template_ref": ref_to_json(self.group_template_ref),
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "Widget":
        return cls(
            class_name=value["class"],
            object_id=value["object_id"],
            record_offset=int(value["record_offset"]),
            values_offset=int(value["values_offset"]),
            end_offset=int(value["end_offset"]),
            bit_count=int(value["bit_count"]),
            mask=bytes.fromhex(value["mask"]),
            position=[float(x) for x in value["position"]],
            pivot=[float(x) for x in value["pivot"]],
            rotation=float(value["rotation"]),
            scale=[float(x) for x in value["scale"]],
            consider_size=bool(value["consider_size"]),
            anchor_point=enum_value(ANCHOR_POINT, value.get("anchor_point_value", value.get("anchor_point", 0))),
            x_repositioning=enum_value(LAYOUT_METRICS, value.get("x_repositioning_value", value.get("x_repositioning", 0))),
            y_repositioning=enum_value(LAYOUT_METRICS, value.get("y_repositioning_value", value.get("y_repositioning", 0))),
            width_resizing=enum_value(LAYOUT_METRICS, value.get("width_resizing_value", value.get("width_resizing", 0))),
            height_resizing=enum_value(LAYOUT_METRICS, value.get("height_resizing_value", value.get("height_resizing", 0))),
            aspect_ratio=enum_value(ASPECT_RATIO, value.get("aspect_ratio_value", value.get("aspect_ratio", 0))),
            color_tint=color_type_from_json(value["color_tint"]),
            alpha_tint=float(value["alpha_tint"]),
            blending_mode=enum_value(BLENDING_MODE, value.get("blending_mode_value", value.get("blending_mode", 0))),
            visible=bool(value["visible"]),
            masked=bool(value["masked"]),
            mask_mode=enum_value(MASK_MODE, value.get("mask_mode_value", value.get("mask_mode", 0))),
            activate_layer=bool(value["activate_layer"]),
            name=value.get("name", ""),
            name_flags=int(value.get("name_flags", 1)),
            alpha_offset=int(value.get("alpha_offset", 0)),
            blend_offset=int(value.get("blend_offset", 0)),
            visible_offset=int(value.get("visible_offset", 0)),
            masked_offset=int(value.get("masked_offset", 0)),
            maskmode_offset=int(value.get("maskmode_offset", 0)),
            activate_offset=int(value.get("activate_offset", 0)),
            parsed_full=bool(value.get("parsed_full", False)),
            property_values=[property_value_from_json(v) for v in value.get("property_values", [])],
            components=[component_from_json(v) for v in value.get("components", [])],
            game_object_ref=ref_from_json(value.get("game_object_ref", {})),
            enum_entry=int(value.get("enum_entry", 0)),
            effects_count=int(value.get("effects_count", 0)),
            name_crc=int(value.get("name_crc", 0)),
            z_index=int(value.get("z_index", 0)),
            is_static=bool(value.get("is_static", False)),
            template_ref=ref_from_json(value.get("template_ref", {})),
            widget_type_ref=ref_from_json(value.get("widget_type_ref", {})),
            current_gameobject_ref=ref_from_json(value.get("current_gameobject_ref", {})),
            current_enum_value=int(value.get("current_enum_value", 0)),
            group_template_ref=ref_from_json(value.get("group_template_ref", {})),
        )

# --------------------------------------------------------------------------
# Record parsing / encoding
# --------------------------------------------------------------------------


def parse_widget(tail: bytes, record_offset: int) -> Widget:
    r = Reader(tail, record_offset)
    guid_bytes = r.guid()
    object_id = str(uuid.UUID(bytes_le=guid_bytes))
    class_crc = r.u32()
    class_name = next((name for name in WIDGET_CLASSES if crc32_name(name) == class_crc), None)
    if class_name is None:
        raise PhoenixError(f"not a widget record at {record_offset:#x} (class CRC {class_crc:#x})")
    bit_count = r.u8()
    mask_len = (bit_count + 7) // 8
    mask = r.take(mask_len)
    bits = mask_bits(bit_count, mask)
    if not bits or bits[0] != 0:
        raise PhoenixError(f"unexpected widget mask at {record_offset:#x}: {mask.hex()}")
    values_offset = r.pos

    position = r.floats(3)
    pivot = r.floats(3)
    rotation = r.f32()
    scale = r.floats(3)
    consider_size = bool(r.u8())
    anchor = r.u32()
    xrep = r.u32()
    yrep = r.u32()
    wres = r.u32()
    hres = r.u32()
    aspect = r.u32()
    color_tint = read_color_type(r)
    alpha_offset = r.pos
    alpha = r.f32()
    blend_offset = r.pos
    blending = r.u32()
    visible_offset = r.pos
    visible = bool(r.u8())
    masked_offset = r.pos
    masked = bool(r.u8())
    maskmode_offset = r.pos
    maskmode = r.u32()
    activate_offset = r.pos
    activate = bool(r.u8())

    widget = Widget(
        class_name=class_name,
        object_id=object_id,
        record_offset=record_offset,
        values_offset=values_offset,
        end_offset=r.pos,
        bit_count=bit_count,
        mask=mask,
        position=position,
        pivot=pivot,
        rotation=rotation,
        scale=scale,
        consider_size=consider_size,
        anchor_point=anchor,
        x_repositioning=xrep,
        y_repositioning=yrep,
        width_resizing=wres,
        height_resizing=hres,
        aspect_ratio=aspect,
        color_tint=color_tint,
        alpha_tint=alpha,
        blending_mode=blending,
        visible=visible,
        masked=masked,
        mask_mode=maskmode,
        activate_layer=activate,
        alpha_offset=alpha_offset,
        blend_offset=blend_offset,
        visible_offset=visible_offset,
        masked_offset=masked_offset,
        maskmode_offset=maskmode_offset,
        activate_offset=activate_offset,
    )

    if class_name in FULL_RECORD_CLASSES:
        _parse_full_record(r, widget)
    return widget


def _parse_full_record(r: Reader, widget: Widget) -> None:
    if widget.class_name == "ContainerWidgetInstance":
        expected_count, expected_mask = 31, bytes.fromhex("7ffffffe")
    elif widget.class_name == "GroupInstance":
        expected_count, expected_mask = 29, bytes.fromhex("7ffffff8")
    else:  # pragma: no cover
        raise PhoenixError(f"no full-record layout for {widget.class_name}")
    if widget.bit_count != expected_count or widget.mask != expected_mask:
        raise PhoenixError(
            f"{widget.class_name} schema changed: count={widget.bit_count} mask={widget.mask.hex()}"
        )

    count = r.u8()
    widget.property_values = [read_property_value(r) for _ in range(count)]
    widget.game_object_ref = read_ref(r)
    widget.enum_entry = r.u32()
    widget.effects_count = r.u8()
    if widget.effects_count:
        raise PhoenixError("non-empty Effects array is not modeled")
    count = r.u8()
    widget.components = [read_component(r) for _ in range(count)]
    widget.name_crc = r.u32()
    widget.name, widget.name_flags = r.string()
    widget.z_index = r.u32()
    widget.is_static = bool(r.u8())
    if widget.class_name == "ContainerWidgetInstance":
        widget.template_ref = read_ref(r)
        widget.widget_type_ref = read_ref(r)
        widget.current_gameobject_ref = read_ref(r)
        widget.current_enum_value = r.u32()
    else:
        widget.group_template_ref = read_ref(r)
    widget.end_offset = r.pos
    widget.parsed_full = True


def encode_widget(widget: Widget) -> bytes:
    w = Writer()
    w.raw(uuid.UUID(widget.object_id).bytes_le)
    w.u32(crc32_name(widget.class_name)).u8(widget.bit_count).raw(widget.mask)
    w.floats(widget.position).floats(widget.pivot).f32(widget.rotation).floats(widget.scale)
    w.u8(1 if widget.consider_size else 0)
    for value in (
        widget.anchor_point,
        widget.x_repositioning,
        widget.y_repositioning,
        widget.width_resizing,
        widget.height_resizing,
        widget.aspect_ratio,
    ):
        w.u32(value)
    write_color_type(w, widget.color_tint)
    w.f32(widget.alpha_tint).u32(widget.blending_mode)
    w.u8(1 if widget.visible else 0).u8(1 if widget.masked else 0)
    w.u32(widget.mask_mode).u8(1 if widget.activate_layer else 0)

    if widget.parsed_full:
        w.u8(len(widget.property_values))
        for value in widget.property_values:
            write_property_value(w, value)
        write_ref(w, widget.game_object_ref)
        w.u32(widget.enum_entry).u8(widget.effects_count)
        w.u8(len(widget.components))
        for component in widget.components:
            write_component(w, component)
        w.u32(widget.name_crc)
        w.string(widget.name, widget.name_flags)
        w.u32(widget.z_index).u8(1 if widget.is_static else 0)
        if widget.class_name == "ContainerWidgetInstance":
            write_ref(w, widget.template_ref)
            write_ref(w, widget.widget_type_ref)
            write_ref(w, widget.current_gameobject_ref)
            w.u32(widget.current_enum_value)
        else:
            write_ref(w, widget.group_template_ref)
        return w.bytes()

    # Prefix-only classes: keep the rest of the record byte-for-byte.
    raise PhoenixError(f"full encoding not implemented for {widget.class_name}")


def patch_widget_prefix(tail: bytearray, widget: Widget) -> None:
    """Rewrite only the fixed widget prefix fields (same size)."""
    struct.pack_into("<3f", tail, widget.values_offset + OFF_POSITION, *widget.position)
    struct.pack_into("<3f", tail, widget.values_offset + OFF_PIVOT, *widget.pivot)
    struct.pack_into("<f", tail, widget.values_offset + OFF_ROTATION, widget.rotation)
    struct.pack_into("<3f", tail, widget.values_offset + OFF_SCALE, *widget.scale)
    tail[widget.values_offset + OFF_CONSIDER_SIZE] = 1 if widget.consider_size else 0
    for offset, value in (
        (OFF_ANCHOR, widget.anchor_point),
        (OFF_XREP, widget.x_repositioning),
        (OFF_YREP, widget.y_repositioning),
        (OFF_WRES, widget.width_resizing),
        (OFF_HRES, widget.height_resizing),
        (OFF_ASPECT, widget.aspect_ratio),
    ):
        struct.pack_into("<I", tail, widget.values_offset + offset, value)
    struct.pack_into("<f", tail, widget.alpha_offset, widget.alpha_tint)
    struct.pack_into("<I", tail, widget.blend_offset, widget.blending_mode)
    tail[widget.visible_offset] = 1 if widget.visible else 0
    tail[widget.masked_offset] = 1 if widget.masked else 0
    struct.pack_into("<I", tail, widget.maskmode_offset, widget.mask_mode)
    tail[widget.activate_offset] = 1 if widget.activate_layer else 0


# --------------------------------------------------------------------------
# Asset
# --------------------------------------------------------------------------


@dataclass
class Asset:
    path: Optional[Path]
    version: int
    flags: int
    json_bytes: bytes
    source: Dict[str, Any]
    tail: bytes
    widgets: List[Widget] = field(default_factory=list)
    magic: bytes = b""
    root_type: str = ""
    skipped_widgets: List[Tuple[str, str, str]] = field(default_factory=list)

    @classmethod
    def from_bytes(cls, data: bytes, path: Optional[Path] = None) -> "Asset":
        if data[:4] != b"SDPX":
            raise PhoenixError(f"{path or '<bytes>'}: expected SDPX header, got {data[:4].hex()}")
        version, flags, json_size, tail_size = struct.unpack_from("<IIII", data, 4)
        if 20 + json_size + tail_size != len(data):
            raise PhoenixError(
                f"{path or '<bytes>'}: SDPX sizes do not match data length "
                f"({20 + json_size + tail_size} != {len(data)})"
            )
        json_bytes = data[20 : 20 + json_size]
        tail = data[20 + json_size :]
        source: Dict[str, Any] = {}
        if flags == 1:
            try:
                text = json_bytes.rstrip(b"\r\n\0").decode("utf-8")
                source = json.JSONDecoder().raw_decode(text)[0]
            except (UnicodeDecodeError, json.JSONDecodeError):
                source = {}
        asset = cls(path, version, flags, json_bytes, source, tail)
        asset.magic = tail[:5]
        asset.root_type = MAGIC_TYPES.get(asset.magic, "")
        asset._find_widgets()
        return asset

    @classmethod
    def load(cls, path: Path) -> "Asset":
        return cls.from_bytes(Path(path).read_bytes(), Path(path))

    def _find_widgets(self) -> None:
        obj = self.source.get("Object", {})
        entries = obj.get("WidgetInstances", [])
        if not isinstance(entries, list):
            return
        for entry in entries:
            widget_obj = entry.get("Object", {})
            class_name = widget_obj.get("Class")
            object_id = widget_obj.get("ObjectID")
            if class_name not in WIDGET_CLASSES or not object_id:
                continue
            try:
                guid_bytes = uuid.UUID(object_id).bytes_le
            except ValueError:
                continue
            class_bytes = struct.pack("<I", crc32_name(class_name))
            search = 0
            record_offset = None
            while True:
                index = self.tail.find(guid_bytes, search)
                if index < 0:
                    break
                if self.tail[index + 16 : index + 20] == class_bytes:
                    record_offset = index
                    break
                search = index + 1
            if record_offset is None:
                continue
            try:
                widget = parse_widget(self.tail, record_offset)
            except PhoenixError as error:
                self.skipped_widgets.append((object_id, class_name, str(error)))
                continue
            widget.name = widget.name or widget_obj.get("Name", "")
            self.widgets.append(widget)

    # -- editing ---------------------------------------------------------

    def widget(self, name: str) -> Widget:
        for item in self.widgets:
            if item.name == name or item.object_id == name:
                return item
        raise KeyError(f"widget {name!r} not found")

    def patch(self, name: str, **changes: Any) -> Widget:
        widget = self.widget(name)
        for key, value in changes.items():
            if key == "scale":
                widget.set_scale(value)
            elif key == "aspect_ratio":
                widget.set_aspect_ratio(value)
            elif key == "anchor_point":
                widget.set_anchor_point(value)
            elif key == "x_repositioning":
                widget.set_repositioning(x=value)
            elif key == "y_repositioning":
                widget.set_repositioning(y=value)
            elif key == "width_resizing":
                widget.set_resizing(width=value)
            elif key == "height_resizing":
                widget.set_resizing(height=value)
            elif key == "alpha_tint":
                widget.set_alpha_tint(value)
            elif key == "visible":
                widget.set_visible(value)
            else:
                raise KeyError(f"unsupported edit {key!r}")
        return widget

    # -- encoding --------------------------------------------------------

    def encode(self) -> bytes:
        tail = bytearray(self.tail)
        for widget in self.widgets:
            if widget.parsed_full:
                encoded = encode_widget(widget)
                original = widget.end_offset - widget.record_offset
                if len(encoded) != original:
                    raise PhoenixError(
                        f"{widget.name}: record length changed {original} -> {len(encoded)}; "
                        "same-length edits only"
                    )
                tail[widget.record_offset : widget.end_offset] = encoded
            else:
                patch_widget_prefix(tail, widget)
        json_bytes = self.json_bytes
        return (
            b"SDPX"
            + struct.pack("<IIII", self.version, self.flags, len(json_bytes), len(tail))
            + json_bytes
            + bytes(tail)
        )

    def save(self, path: Path) -> None:
        Path(path).write_bytes(self.encode())

    def to_dict(self, include_source: bool = True, include_raw: bool = True) -> Dict[str, Any]:
        model: Dict[str, Any] = {
            "format": "sdpx/phoenix",
            "version": self.version,
            "flags": self.flags,
            "magic": self.magic.decode("ascii", "replace"),
            "root_type": self.root_type,
            "widgets": [widget.to_dict() for widget in self.widgets],
        }
        if include_source:
            model["source"] = self.source
        if include_raw:
            model["json_bytes"] = base64.b64encode(self.json_bytes).decode("ascii")
            model["tail"] = base64.b64encode(self.tail).decode("ascii")
        return model

    @classmethod
    def from_dict(cls, model: Dict[str, Any]) -> "Asset":
        json_bytes = base64.b64decode(model["json_bytes"])
        tail = base64.b64decode(model["tail"])
        source = model.get("source")
        if not source:
            source = {}
            if model.get("flags", 1) == 1:
                try:
                    source = json.JSONDecoder().raw_decode(
                        json_bytes.rstrip(b"\r\n\0").decode("utf-8")
                    )[0]
                except (UnicodeDecodeError, json.JSONDecodeError):
                    source = {}
        asset = cls(
            None,
            int(model["version"]),
            int(model["flags"]),
            json_bytes,
            source,
            tail,
        )
        asset.magic = tail[:5]
        asset.root_type = MAGIC_TYPES.get(asset.magic, "")
        asset.widgets = [Widget.from_dict(item) for item in model.get("widgets", [])]
        return asset


# --------------------------------------------------------------------------
# asset patch rule generation
# --------------------------------------------------------------------------


def make_rule(asset: Asset, widget: Widget, changes: Dict[str, Any]) -> str:
    """Build a same-length .rule snippet for prefix fields up to AspectRatio."""
    if not changes:
        raise ValueError("no changes requested")
    anchor_end = widget.values_offset + OFF_ASPECT + 4
    base = 20 + len(asset.json_bytes)
    if not rule_fits_page(widget.record_offset, anchor_end, base):
        raise PhoenixError(
            f"{widget.name or widget.object_id}: rule anchor crosses a "
            f"{PAGE_SIZE}-byte page boundary"
        )
    find = bytearray(asset.tail[widget.record_offset : anchor_end])
    before = widget.to_dict()
    asset.patch(widget.name or widget.object_id, **changes)
    encoded = asset.encode()
    replace = encoded[base + widget.record_offset : base + anchor_end]
    widget.__dict__.update(Widget.from_dict(before).__dict__)

    if len(find) != len(replace):
        raise PhoenixError("rule anchor length changed")
    if find == replace:
        raise PhoenixError("edit did not change the rule anchor")
    occurrences = asset.tail.count(bytes(find))
    if occurrences != 1:
        raise PhoenixError(f"anchor is not unique ({occurrences} occurrences)")

    label = widget.name or widget.object_id
    lines = [f"# {label} [{widget.class_name}]"]
    for key, value in changes.items():
        lines.append(f"# {key}: {before.get(key)} -> {value}")
    lines.append(f"find={base64.b64encode(bytes(find)).decode('ascii')}")
    lines.append(f"replace={base64.b64encode(replace).decode('ascii')}")
    return "\n".join(lines) + "\n"


def _changes_from_args(args: argparse.Namespace) -> Dict[str, Any]:
    changes: Dict[str, Any] = {}
    if getattr(args, "scale", None):
        changes["scale"] = args.scale
    if getattr(args, "aspect_ratio", None):
        changes["aspect_ratio"] = args.aspect_ratio
    if getattr(args, "anchor_point", None):
        changes["anchor_point"] = args.anchor_point
    if getattr(args, "x_repositioning", None):
        changes["x_repositioning"] = args.x_repositioning
    if getattr(args, "y_repositioning", None):
        changes["y_repositioning"] = args.y_repositioning
    if getattr(args, "width_resizing", None):
        changes["width_resizing"] = args.width_resizing
    if getattr(args, "height_resizing", None):
        changes["height_resizing"] = args.height_resizing
    if getattr(args, "alpha_tint", None) is not None:
        changes["alpha_tint"] = args.alpha_tint
    if getattr(args, "visible", None) is not None:
        changes["visible"] = bool(args.visible)
    return changes


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def _print_widgets(asset: Asset) -> None:
    print(f"{asset.path} ({asset.root_type})")
    for widget in asset.widgets:
        print(
            f"  {widget.name or widget.object_id} [{widget.class_name}] "
            f"scale={widget.scale} anchor={enum_name(ANCHOR_POINT, widget.anchor_point)} "
            f"xrep={enum_name(LAYOUT_METRICS, widget.x_repositioning)} "
            f"yrep={enum_name(LAYOUT_METRICS, widget.y_repositioning)} "
            f"wres={enum_name(LAYOUT_METRICS, widget.width_resizing)} "
            f"hres={enum_name(LAYOUT_METRICS, widget.height_resizing)} "
            f"aspect={enum_name(ASPECT_RATIO, widget.aspect_ratio)}"
        )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect/patch Snowdrop Phoenix .pnxgamedata assets")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="list widgets in an asset")
    p_list.add_argument("asset")

    p_dump = sub.add_parser("dump", help="dump the decoded model as JSON")
    p_dump.add_argument("asset")
    p_dump.add_argument("-o", "--output")
    p_dump.add_argument("--no-source", action="store_true")
    p_dump.add_argument("--no-raw", action="store_true")

    p_patch = sub.add_parser("patch", help="edit widget fields and write an asset")
    p_patch.add_argument("asset")
    p_patch.add_argument("--widget", required=True)
    p_patch.add_argument("-o", "--output", required=True)
    p_patch.add_argument("--scale", type=float, nargs="+")
    p_patch.add_argument("--aspect-ratio")
    p_patch.add_argument("--anchor-point")
    p_patch.add_argument("--x-repositioning")
    p_patch.add_argument("--y-repositioning")
    p_patch.add_argument("--width-resizing")
    p_patch.add_argument("--height-resizing")
    p_patch.add_argument("--alpha-tint", type=float)
    p_patch.add_argument("--visible", type=int, choices=(0, 1))

    p_round = sub.add_parser("roundtrip", help="verify decode -> encode is byte-identical")
    p_round.add_argument("asset")
    p_round.add_argument("-o", "--output")

    p_rule = sub.add_parser("rule", help="emit an asset patch .rule for a widget edit")
    p_rule.add_argument("asset")
    p_rule.add_argument("--widget", required=True)
    p_rule.add_argument("-o", "--output")
    p_rule.add_argument("--scale", type=float, nargs="+")
    p_rule.add_argument("--aspect-ratio")
    p_rule.add_argument("--anchor-point")
    p_rule.add_argument("--x-repositioning")
    p_rule.add_argument("--y-repositioning")
    p_rule.add_argument("--width-resizing")
    p_rule.add_argument("--height-resizing")

    args = parser.parse_args(argv)
    asset = Asset.load(Path(args.asset))

    if args.command == "list":
        _print_widgets(asset)
        return 0

    if args.command == "dump":
        text = json.dumps(
            asset.to_dict(include_source=not args.no_source, include_raw=not args.no_raw),
            indent=2,
        )
        if args.output:
            Path(args.output).write_text(text + "\n")
        else:
            print(text)
        return 0

    if args.command == "patch":
        changes = _changes_from_args(args)
        asset.patch(args.widget, **changes)
        data = asset.encode()
        Path(args.output).write_bytes(data)
        print(f"wrote {args.output} ({len(data)} bytes)")
        return 0

    if args.command == "rule":
        try:
            text = make_rule(asset, asset.widget(args.widget), _changes_from_args(args))
        except ValueError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        if args.output:
            Path(args.output).write_text(text)
        else:
            print(text, end="")
        return 0

    if args.command == "roundtrip":
        original = Path(args.asset).read_bytes()
        encoded = asset.encode()
        if encoded != original:
            print("MISMATCH", file=sys.stderr)
            for index, (a, b) in enumerate(zip(encoded, original)):
                if a != b:
                    print(f"first difference at {index:#x}: {a:#x} != {b:#x}", file=sys.stderr)
                    break
            return 1
        if args.output:
            Path(args.output).write_bytes(encoded)
        print(f"OK: {len(asset.widgets)} widgets, {len(encoded)} bytes")
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
