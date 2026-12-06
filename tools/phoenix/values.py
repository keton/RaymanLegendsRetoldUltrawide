"""Nested Phoenix values: binary decode/encode and JSON-model conversion.

Covers ColorType, PropertyValue, AnyValue, ComponentInstance, and
EffectInstance payloads.
"""

from __future__ import annotations

import base64
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .schema import ANY_VALUE_TYPES, PhoenixError, Reader, Writer, crc32_name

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


EFFECT_CLASS_CRC = crc32_name("EffectInstance")
EFFECT_BIT_COUNT = 5
EFFECT_MASK = bytes.fromhex("78")


def read_effect_instance(r: Reader) -> Dict[str, Any]:
    class_crc, bit_count, mask = read_object_header(r)
    if class_crc != EFFECT_CLASS_CRC or bit_count != EFFECT_BIT_COUNT or mask != EFFECT_MASK:
        raise PhoenixError(
            f"EffectInstance schema changed: crc={class_crc:#x} "
            f"count={bit_count} mask={mask.hex()}"
        )
    bits = mask_bits(bit_count, mask)
    unique_id = r.u32()
    template_ref = read_ref(r)
    debug_name, debug_name_flags = r.string()
    image_count = r.u8()
    images = [read_ref(r) for _ in range(image_count)]
    return {
        "class_crc": class_crc,
        "bit_count": bit_count,
        "mask": mask,
        "bits": bits,
        "unique_id": unique_id,
        "template_ref": template_ref,
        "debug_name": debug_name,
        "debug_name_flags": debug_name_flags,
        "images": images,
    }


def write_effect_instance(w: Writer, value: Dict[str, Any]) -> None:
    w.raw(b"\x02\x00").u32(value["class_crc"]).u8(value["bit_count"]).raw(value["mask"])
    w.u32(value["unique_id"])
    write_ref(w, value["template_ref"])
    w.string(value["debug_name"], value["debug_name_flags"])
    w.u8(len(value["images"]))
    for image in value["images"]:
        write_ref(w, image)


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


def effect_to_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "class_crc": value["class_crc"],
        "bit_count": value["bit_count"],
        "mask": value["mask"].hex(),
        "bits": value["bits"],
        "unique_id": value["unique_id"],
        "template_ref": ref_to_json(value["template_ref"]),
        "debug_name": value["debug_name"],
        "debug_name_flags": value["debug_name_flags"],
        "images": [ref_to_json(image) for image in value["images"]],
    }


def effect_from_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "class_crc": int(value["class_crc"]),
        "bit_count": int(value["bit_count"]),
        "mask": bytes.fromhex(value["mask"]),
        "bits": value.get("bits", []),
        "unique_id": int(value["unique_id"]),
        "template_ref": ref_from_json(value["template_ref"]),
        "debug_name": value["debug_name"],
        "debug_name_flags": int(value["debug_name_flags"]),
        "images": [ref_from_json(image) for image in value["images"]],
    }


CLASS_FIELD_REF_KEYS = {"image_ref", "loadable_asset_group_ref", "text_style_ref"}


def class_fields_to_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        key: ref_to_json(item) if key in CLASS_FIELD_REF_KEYS else item
        for key, item in value.items()
    }


def class_fields_from_json(value: Dict[str, Any]) -> Dict[str, Any]:
    return {
        key: ref_from_json(item) if key in CLASS_FIELD_REF_KEYS else item
        for key, item in value.items()
    }

