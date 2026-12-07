#!/usr/bin/env python3
"""Synthetic decode/encode test for the phoenix library. No game data required.

Builds three small SDPX assets in memory:

- a scene with one Image and one Label widget record, a root header, and a
  two-entry type table;
- a scene with a root Image plus one Label in a GroupTemplate and another in a
  nested GroupTemplate;
- an EnumAsset root with one EnumEntry and one ConversionRule.

Then checks decode -> encode identity, a one-field edit, group-widget prefix
edits, and the JSON model round-trip, matching what verify_phoenix.py does
against the retail corpus.
Run by build.sh/CI.
"""
import base64
import json
import struct
import sys
import uuid
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

from phoenix import (  # noqa: E402
    ASSET_TYPE,
    Asset,
    CUSTOM_PROPERTY_TYPE,
    ConversionRuleRecord,
    ConversionValueRecord,
    EnumAssetBody,
    EnumEntryRecord,
    RootObject,
    Widget,
    crc32_name,
    encode_widget,
    write_enum_asset_body,
)
from phoenix.rule import make_rule  # noqa: E402
from phoenix.schema import OFF_ASPECT  # noqa: E402

HEADER = b"PHXSC" + bytes.fromhex("1905010901cef4b1baf01c")
TYPE_ID = b"\x22" * 16
TOLERANCE = 2e-4
PAGE_SIZE = 65536

failures = []


def check(ok, message):
    if not ok:
        failures.append(message)


def close(a, b):
    return all(abs(float(x) - float(y)) <= TOLERANCE for x, y in zip(a, b))


def color_tint():
    return {
        "class_crc": crc32_name("ColorType"),
        "bit_count": 4,
        "mask": b"\x70",
        "bits": [0, 1, 1, 1],
        "palette_ref": (0, 0, None),
        "referenced_color": 0,
        "color": {
            "class_crc": crc32_name("Color"),
            "bit_count": 4,
            "mask": b"\x70",
            "bits": [0, 1, 1, 1],
            "rgb": [255, 255, 255],
        },
    }


def make_widget(class_name, object_id, name):
    if class_name == "ImageWidgetInstance":
        bit_count, mask = 38, bytes.fromhex("7ffffffffc")
        class_fields = {
            "image_ref": (0, 0, None),
            "dynamic_image_id": "",
            "dynamic_image_id_flags": 0,
            "texture_filtering": 1,
            "texture_addressing_mode": 1,
            "uv_offset": [0.0, 0.0],
            "uv_scale": [1.0, 1.0],
            "uv_rotation": 0.0,
            "uv_apply_rotation_after_scale": False,
            "dynamic_image_sizing": 0,
            "fill_mode": 0,
        }
    else:
        bit_count, mask = 56, bytes.fromhex("7fffffffffffff")
        class_fields = {
            "text": "Prompt",
            "text_flags": 1,
            "displayed_text": "",
            "displayed_text_flags": 0,
            "html": False,
            "visuals_affect_line_height": False,
            "localization_id": "",
            "localization_id_flags": 0,
            "post_process_text": False,
            "loadable_asset_group_ref": (0, 0, None),
            "allow_resize": False,
            "resize_anchor": 0,
            "text_style_ref": (0, 0, None),
            "alignment_x": 0,
            "flip_when_rtl": False,
            "alignment_y": 0,
            "line_spacing": 1.0,
            "letter_spacing": 0.0,
            "relative_offset_y": 0.0,
            "absolute_offset_y": 0.0,
            "text_plane": [1.0, 1.0],
            "horizontal_overflow": 0,
            "horizontal_sizing": 0,
            "vertical_overflow": 0,
            "vertical_sizing": 0,
            "max_char_count_per_line": 0.0,
            "max_line_count": 0.0,
            "displayed_offset": [0.0, 0.0, 0.0],
            "displayed_size": [0.0, 0.0],
            "baseline_y": 0.0,
            "active_area_type": 0,
        }
    return Widget(
        class_name=class_name,
        object_id=object_id,
        record_offset=0,
        values_offset=0,
        end_offset=0,
        bit_count=bit_count,
        mask=mask,
        position=[1.0, 2.0, 0.0],
        pivot=[0.5, 0.5, 0.0],
        rotation=0.0,
        scale=[1.0, 1.0, 1.0],
        consider_size=True,
        anchor_point=4,
        x_repositioning=0,
        y_repositioning=0,
        width_resizing=0,
        height_resizing=0,
        aspect_ratio=2,
        color_tint=color_tint(),
        alpha_tint=1.0,
        blending_mode=0,
        visible=True,
        masked=False,
        mask_mode=0,
        activate_layer=True,
        name=name,
        name_flags=1,
        name_crc=crc32_name(name),
        parsed_full=True,
        class_fields=class_fields,
    )


def type_entry(class_name, count):
    return (
        struct.pack("<I", crc32_name(class_name))
        + TYPE_ID
        + bytes([count])
    )


def root_record(object_id, class_name, mask):
    return uuid.UUID(object_id).bytes_le + struct.pack("<I", crc32_name(class_name)) + mask


def sdpx(source, tail):
    json_bytes = json.dumps(source, separators=(",", ":")).encode()
    header = b"SDPX" + struct.pack("<IIII", 1, 1, len(json_bytes), len(tail))
    return header + json_bytes + tail, json_bytes


def build_scene(pad=0):
    image_id, label_id, scene_id = (str(uuid.uuid4()) for _ in range(3))
    image = make_widget("ImageWidgetInstance", image_id, "Image")
    label = make_widget("LabelWidgetInstance", label_id, "Label")
    tail = (
        HEADER
        + bytes([2])
        + type_entry("ImageWidgetInstance", 1)
        + type_entry("LabelWidgetInstance", 1)
        + encode_widget(image)
        + encode_widget(label)
        + root_record(scene_id, "SceneTemplate", b"\x02\x40")
    )
    source = {
        "Object": {
            "Class": "SceneTemplate",
            "ObjectID": scene_id,
            "WidgetInstances": [
                {"Object": {"Class": "ImageWidgetInstance", "ObjectID": image_id}},
                {"Object": {"Class": "LabelWidgetInstance", "ObjectID": label_id}},
            ],
        }
    }
    if pad:
        source["Padding"] = "x" * pad
    return sdpx(source, tail)


def build_group_scene():
    image_id, group_label_id, nested_label_id, scene_id, group_id, nested_group_id = (
        str(uuid.uuid4()) for _ in range(6)
    )
    image = make_widget("ImageWidgetInstance", image_id, "Image")
    group_label = make_widget("LabelWidgetInstance", group_label_id, "GroupLabel")
    nested_label = make_widget("LabelWidgetInstance", nested_label_id, "NestedLabel")
    tail = (
        HEADER
        + bytes([2])
        + type_entry("ImageWidgetInstance", 1)
        + type_entry("LabelWidgetInstance", 2)
        + encode_widget(image)
        + encode_widget(group_label)
        + encode_widget(nested_label)
        + root_record(scene_id, "SceneTemplate", b"\x02\x40")
    )
    source = {
        "Object": {
            "Class": "SceneTemplate",
            "ObjectID": scene_id,
            "WidgetInstances": [
                {"Object": {"Class": "ImageWidgetInstance", "ObjectID": image_id}},
            ],
            "Groups": [
                {
                    "Object": {
                        "Class": "GroupTemplate",
                        "ObjectID": group_id,
                        "WidgetInstances": [
                            {"Object": {"Class": "LabelWidgetInstance", "ObjectID": group_label_id}}
                        ],
                        "Groups": [
                            {
                                "Object": {
                                    "Class": "GroupTemplate",
                                    "ObjectID": nested_group_id,
                                    "WidgetInstances": [
                                        {
                                            "Object": {
                                                "Class": "LabelWidgetInstance",
                                                "ObjectID": nested_label_id,
                                            }
                                        }
                                    ],
                                }
                            }
                        ],
                    }
                }
            ],
        }
    }
    return sdpx(source, tail)


def build_enum():
    enum_id = str(uuid.uuid4())
    mask = b"\x70"
    body = EnumAssetBody(
        "",
        0,
        ASSET_TYPE["Enum"],
        [EnumEntryRecord("", 0, 42, 2, b"\x40")],
        [
            ConversionRuleRecord(
                "",
                0,
                7,
                CUSTOM_PROPERTY_TYPE["Float32"],
                [
                    ConversionValueRecord(
                        42, {"kind": 0, "type": "Float", "value": 1.5}, 3, b"\x60"
                    )
                ],
                (0, 0, None),
                5,
                b"\x78",
            )
        ],
        0,
    )
    record_offset = len(HEADER) + 1  # magic+header, then an empty type table
    root = RootObject(enum_id, "EnumAsset", record_offset, 0, 4, mask)
    root.values_offset = record_offset + 16 + 4 + 1 + len(mask)
    tail = (
        b"PHXEN"
        + HEADER[5:]
        + b"\x00"
        + root_record(enum_id, "EnumAsset", bytes([4]) + mask)
        + write_enum_asset_body(body, root)
    )
    source = {"Object": {"Class": "EnumAsset", "ObjectID": enum_id}}
    return sdpx(source, tail)


def check_scene():
    data, json_bytes = build_scene()
    asset = Asset.from_bytes(data)
    check(len(asset.widgets) == 2, f"scene: expected 2 widgets, got {len(asset.widgets)}")
    check(len(asset.type_table) == 2, "scene: type table not parsed")
    check(asset.type_table[0].class_name == "ImageWidgetInstance", "scene: type table name")
    check(asset.root_object is not None, "scene: root header not parsed")
    check(asset.encode() == data, "scene: decode -> encode mismatch")

    image = asset.widget("Image")
    label = asset.widget("Label")
    check(image.class_name == "ImageWidgetInstance", "scene: image class")
    check(label.class_name == "LabelWidgetInstance", "scene: label class")
    check(close(image.class_fields["uv_scale"], [1.0, 1.0]), "scene: image uv_scale")
    check(label.class_fields["text"] == "Prompt", "scene: label text")

    base = 20 + len(json_bytes)
    start = base + image.record_offset
    end = base + image.end_offset
    old = list(image.class_fields["uv_scale"])
    new = [value + 1.0 for value in old]
    image.class_fields["uv_scale"] = new
    try:
        edited = asset.encode()
    finally:
        image.class_fields["uv_scale"] = old
    changed = [index for index, (a, b) in enumerate(zip(data, edited)) if a != b]
    check(bool(changed), "scene: image edit changed no bytes")
    check(all(start <= index < end for index in changed), "scene: image edit escaped the record")
    check(
        close(Asset.from_bytes(edited).widget("Image").class_fields["uv_scale"], new),
        "scene: image edit did not decode back",
    )

    model = asset.to_dict(include_source=False, include_raw=True)
    rebuilt = Asset.from_dict(json.loads(json.dumps(model))).encode()
    check(rebuilt == data, "scene: JSON model round-trip mismatch")


def check_group():
    data, json_bytes = build_group_scene()
    asset = Asset.from_bytes(data)
    base = 20 + len(json_bytes)
    names = {widget.name for widget in asset.group_widgets}
    check(names == {"GroupLabel", "NestedLabel"}, f"group: found {sorted(names)}")
    check(len(asset.widgets) == 1, "group: root widget count")
    check(asset.encode() == data, "group: decode -> encode mismatch")

    widget = asset.widget("GroupLabel")
    check(widget.class_name == "LabelWidgetInstance", "group: lookup class")
    aspect_abs = base + widget.values_offset + OFF_ASPECT
    asset.patch("GroupLabel", aspect_ratio=1)
    try:
        edited = asset.encode()
    finally:
        asset.patch("GroupLabel", aspect_ratio=2)
    changed = [index for index, (a, b) in enumerate(zip(data, edited)) if a != b]
    check(changed == [aspect_abs], f"group: edit changed {len(changed)} byte(s)")
    reloaded = Asset.from_bytes(edited)
    check(reloaded.widget("GroupLabel").aspect_ratio == 1, "group: edit did not decode back")
    check(
        reloaded.widget("GroupLabel").class_fields["text"] == "Prompt",
        "group: class-specific tail changed",
    )
    check(reloaded.widget("NestedLabel").aspect_ratio == 2, "group: nested widget changed")

    model = asset.to_dict(include_source=False, include_raw=True)
    rebuilt = Asset.from_dict(json.loads(json.dumps(model))).encode()
    check(rebuilt == data, "group: JSON model round-trip mismatch")


def check_enum():
    data, json_bytes = build_enum()
    asset = Asset.from_bytes(data)
    body = asset.enum_body
    check(body is not None, "enum: body not parsed")
    check(asset.root_object is not None, "enum: root header not parsed")
    check(asset.encode() == data, "enum: decode -> encode mismatch")
    if body is None or asset.root_object is None:
        return
    check(body.asset_type == ASSET_TYPE["Enum"], "enum: asset type")
    check(len(body.entries) == 1 and body.entries[0].unique_id == 42, "enum: entry")
    check(
        len(body.conversion_rules) == 1
        and body.conversion_rules[0].rule_id == 7
        and abs(body.conversion_rules[0].conversion_values[0].value["value"] - 1.5) <= TOLERANCE,
        "enum: conversion rule",
    )

    base = 20 + len(json_bytes)
    start = base + asset.root_object.values_offset
    end = base + asset.root_end_offset
    old = body.asset_type
    new = old ^ 1
    body.asset_type = new
    try:
        edited = asset.encode()
    finally:
        body.asset_type = old
    changed = [index for index, (a, b) in enumerate(zip(data, edited)) if a != b]
    check(bool(changed), "enum: edit changed no bytes")
    check(all(start <= index < end for index in changed), "enum: edit escaped the root body")
    reloaded = Asset.from_bytes(edited)
    check(reloaded.enum_body is not None and reloaded.enum_body.asset_type == new, "enum: edit did not decode back")

    model = asset.to_dict(include_source=False, include_raw=True)
    rebuilt = Asset.from_dict(json.loads(json.dumps(model))).encode()
    check(rebuilt == data, "enum: JSON model round-trip mismatch")


def check_rule_gate(pad=0):
    data, json_bytes = build_scene(pad)
    asset = Asset.from_bytes(data)
    widget = asset.widget("Image")
    text = make_rule(asset, widget, {"aspect_ratio": 3})
    fields = dict(
        line.split("=", 1)
        for line in text.splitlines()
        if "=" in line and not line.startswith("#")
    )
    page_len, page_off = (int(value) for value in fields["page"].split(","))
    find = base64.b64decode(fields["find"])
    page_start = (20 + len(json_bytes) + widget.record_offset) // PAGE_SIZE * PAGE_SIZE
    label = f"rule gate (pad={pad})"
    check(page_len == min(PAGE_SIZE, len(data) - page_start), f"{label}: wrong page length")
    check(
        page_off == 20 + len(json_bytes) + widget.record_offset - page_start,
        f"{label}: wrong page offset",
    )
    check(
        data[page_start + page_off:page_start + page_off + 16] == find[:16],
        f"{label}: find is not at the gate offset",
    )


def main():
    check_scene()
    check_group()
    check_enum()
    check_rule_gate()
    check_rule_gate(70000)
    if failures:
        for message in failures:
            print(f"FAIL: {message}", file=sys.stderr)
        return 1
    print("synthetic phoenix test ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
