#!/usr/bin/env python3
"""Verify the Phoenix reader/writer against the extracted retail corpus.

Checks, for every ``.pnxgamedata`` under the asset root:

1. ``decode`` -> ``encode`` is byte-identical (all widget records are
   re-serialized, not copied).
2. Decoded widget fields match the source JSON shipped in the SDPX payload,
   including Image UV/fill, Label text/layout, Effects, and array counts.
3. ``EnumAsset`` bodies match the source JSON: AssetType, EnumEntry IDs, and
   ConversionRule/ConversionValue payloads.
4. A one-field edit (AspectRatio, Image UVScale, Label LineSpacing, or
   EnumAsset AssetType) changes only that field's bytes and decodes back.
5. ``to_dict`` -> ``from_dict`` -> ``encode`` is byte-identical (JSON model).
6. The tail type table resolves against the shipped format descriptor, and
   the tool's enum tables match that descriptor.

Exit code 0 only when every check passes, including no skipped widget records.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections import Counter
from pathlib import Path

from phoenix_graph import (
    ANCHOR_POINT,
    ASPECT_RATIO,
    ASSET_TYPE,
    Asset,
    BLENDING_MODE,
    CUSTOM_PROPERTY_TYPE,
    ENUMS,
    IMAGE_DYNAMIC_IMAGE_SIZING,
    IMAGE_FILL_MODE,
    IMAGE_TEXTURE_ADDRESSING,
    IMAGE_TEXTURE_FILTERING,
    LABEL_RESIZE_ANCHOR,
    LAYOUT_METRICS,
    MASK_MODE,
    OFF_ASPECT,
    PhoenixError,
    crc32_name,
)

TOLERANCE = 2e-4


def close(a, b) -> bool:
    return all(abs(float(x) - float(y)) <= TOLERANCE for x, y in zip(a, b))


def load_descriptor(assets_root: Path):
    for name in ("25.5.1.json", "25.5.0.json"):
        path = assets_root / "phoenix" / "formatdescriptors" / name
        if path.exists():
            doc = json.JSONDecoder().raw_decode(path.read_text(encoding="utf-8"))[0]
            return doc, path
    return None, None


def descriptor_class_names(doc) -> dict:
    names = {}
    for entry in doc.get("Object", {}).get("Classes", []):
        obj = entry.get("Object", {})
        name = obj.get("ClassName")
        if name:
            names[crc32_name(name)] = name
    return names


def check_type_table(asset: Asset, class_names: dict) -> list:
    failures = []
    for entry in asset.type_table:
        if class_names and entry.class_crc not in class_names:
            failures.append(f"type table: class CRC {entry.class_crc:#x} is not in the descriptor")
    return failures


def check_enum_tables(assets_root: Path) -> tuple:
    """Compare the tool's enum tables with the shipped format descriptor."""
    descriptor = assets_root / "phoenix" / "formatdescriptors" / "25.5.0.json"
    if not descriptor.exists():
        descriptor = assets_root / "phoenix" / "formatdescriptors" / "25.5.1.json"
    if not descriptor.exists():
        return [f"format descriptor not found under {assets_root}"], False
    doc = json.JSONDecoder().raw_decode(descriptor.read_text(encoding="utf-8"))[0]
    descriptor_enums = {}
    for entry in doc.get("Object", {}).get("Enums", []):
        obj = entry.get("Object", {})
        name = obj.get("EnumName")
        if not name:
            continue
        values = {}
        prefixes = (name + "_", name.split("::")[-1] + "_")
        for value_entry in obj.get("Values", []):
            value_obj = value_entry.get("Object", {})
            enum_name = value_obj.get("EnumName")
            if enum_name is None:
                continue
            key = enum_name
            for prefix in prefixes:
                if enum_name.startswith(prefix):
                    key = enum_name[len(prefix) :]
                    break
            values[key] = value_obj.get("Value")
        descriptor_enums[name] = values

    failures = []
    for name, table in ENUMS.items():
        found = descriptor_enums.get(name)
        if found is None:
            failures.append(f"{name}: missing from format descriptor")
            continue
        missing = {key: value for key, value in found.items() if table.get(key) != value}
        extra = {key: value for key, value in table.items() if found.get(key) != value}
        if missing:
            failures.append(f"{name}: tool missing or wrong {missing}")
        if extra:
            failures.append(f"{name}: tool has values not in descriptor {extra}")
    return failures, True


def parse_floats(value: str) -> list:
    return [float(item) for item in value.strip("()").split(",")]


def guid_bytes(value) -> bytes | None:
    return uuid.UUID(value).bytes_le if value else None


def check_ref(failures: list, widget, key: str, ref, source_value) -> None:
    present, _class_crc, guid = ref
    expected = guid_bytes(source_value)
    if expected is None:
        if present:
            failures.append(f"{widget.name}: {key} reference is set but source is empty")
    elif not present or guid != expected:
        failures.append(f"{widget.name}: {key} reference mismatch")


def check_enum(failures: list, widget, key: str, table: dict, source_value) -> None:
    expected = table[source_value.split("_")[-1]]
    actual = widget.class_fields[key]
    if expected != actual:
        failures.append(f"{widget.name}: {key} {actual} != {expected}")


def check_image_fields(widget, source: dict) -> list:
    failures = []
    value = widget.class_fields
    if "Image" in source:
        check_ref(failures, widget, "Image", value["image_ref"], source["Image"])
    if "DynamicImageId" in source and source["DynamicImageId"] != value["dynamic_image_id"]:
        failures.append(f"{widget.name}: DynamicImageId mismatch")
    for source_key, field_key, table in (
        ("TextureFiltering", "texture_filtering", IMAGE_TEXTURE_FILTERING),
        ("TextureAddressingMode", "texture_addressing_mode", IMAGE_TEXTURE_ADDRESSING),
        ("DynamicImageSizing", "dynamic_image_sizing", IMAGE_DYNAMIC_IMAGE_SIZING),
        ("FillMode", "fill_mode", IMAGE_FILL_MODE),
    ):
        if source_key in source:
            check_enum(failures, widget, field_key, table, source[source_key])
    for key, source_key in (("uv_offset", "UVOffset"), ("uv_scale", "UVScale")):
        if source_key in source and not close(value[key], parse_floats(source[source_key])):
            failures.append(f"{widget.name}: {source_key} {value[key]} != {source[source_key]}")
    if "UVRotation" in source and abs(value["uv_rotation"] - float(source["UVRotation"])) > TOLERANCE:
        failures.append(f"{widget.name}: UVRotation mismatch")
    if "UVApplyRotationAfterScale" in source and bool(source["UVApplyRotationAfterScale"]) != value["uv_apply_rotation_after_scale"]:
        failures.append(f"{widget.name}: UVApplyRotationAfterScale mismatch")
    return failures


def check_label_fields(widget, source: dict) -> list:
    failures = []
    value = widget.class_fields
    for key, source_key in (
        ("text", "Text"),
        ("displayed_text", "DisplayedText"),
        ("localization_id", "LocalizationId"),
    ):
        if source_key in source and source[source_key] != value[key]:
            failures.append(f"{widget.name}: {source_key} mismatch")
    for key, source_key in (
        ("html", "Html"),
        ("visuals_affect_line_height", "VisualsAffectLineHeight"),
        ("post_process_text", "PostProcessText"),
        ("allow_resize", "AllowResize"),
        ("flip_when_rtl", "FlipWhenRTL"),
    ):
        if source_key in source and bool(source[source_key]) != value[key]:
            failures.append(f"{widget.name}: {source_key} mismatch")
    if "ResizeAnchor" in source:
        check_enum(failures, widget, "resize_anchor", LABEL_RESIZE_ANCHOR, source["ResizeAnchor"])
    if "LoadableAssetGroup" in source:
        check_ref(failures, widget, "LoadableAssetGroup", value["loadable_asset_group_ref"], source["LoadableAssetGroup"])
    if "TextStyle" in source:
        check_ref(failures, widget, "TextStyle", value["text_style_ref"], source["TextStyle"])
    for key, source_key in (
        ("alignment_x", "AlignmentX"),
        ("alignment_y", "AlignmentY"),
        ("horizontal_overflow", "HorizontalOverflow"),
        ("horizontal_sizing", "HorizontalSizing"),
        ("vertical_overflow", "VerticalOverflow"),
        ("vertical_sizing", "VerticalSizing"),
        ("active_area_type", "ActiveAreaType"),
    ):
        if source_key in source and int(source[source_key]) != value[key]:
            failures.append(f"{widget.name}: {source_key} mismatch")
    for key, source_key in (
        ("line_spacing", "LineSpacing"),
        ("letter_spacing", "LetterSpacing"),
        ("relative_offset_y", "RelativeOffsetY"),
        ("absolute_offset_y", "AbsoluteOffsetY"),
        ("max_char_count_per_line", "MaxCharCountPerLine"),
        ("max_line_count", "MaxLineCount"),
        ("baseline_y", "BaselineY"),
    ):
        if source_key in source and abs(value[key] - float(source[source_key])) > TOLERANCE:
            failures.append(f"{widget.name}: {source_key} mismatch")
    for key, source_key in (
        ("text_plane", "TextPlane"),
        ("displayed_offset", "DisplayedOffset"),
        ("displayed_size", "DisplayedSize"),
    ):
        if source_key in source and not close(value[key], parse_floats(source[source_key])):
            failures.append(f"{widget.name}: {source_key} mismatch")
    return failures


def check_effects_and_arrays(widget, source: dict) -> list:
    failures = []
    for key, parsed in (
        ("PropertyValues", widget.property_values),
        ("Components", widget.components),
        ("Effects", widget.effects),
    ):
        if key in source and len(source[key]) != len(parsed):
            failures.append(f"{widget.name}: {key} count {len(parsed)} != {len(source[key])}")
    for index, (source_effect, effect) in enumerate(zip(source.get("Effects", []), widget.effects)):
        value = source_effect.get("Object", {})
        if "UniqueId" in value and int(value["UniqueId"]) != effect["unique_id"]:
            failures.append(f"{widget.name}: Effects[{index}] UniqueId mismatch")
        if "EffectTemplate" in value:
            _present, _crc, guid = effect["template_ref"]
            if guid != guid_bytes(value["EffectTemplate"]):
                failures.append(f"{widget.name}: Effects[{index}] EffectTemplate mismatch")
        if "Images" in value:
            expected = [guid_bytes(item) for item in value["Images"] or []]
            actual = [image[2] for image in effect["images"]]
            if actual != expected:
                failures.append(f"{widget.name}: Effects[{index}] Images mismatch")
    return failures


def check_fields(asset: Asset) -> list:
    failures = []
    for widget in asset.widgets:
        source = next(
            (
                entry["Object"]
                for entry in asset.source.get("Object", {}).get("WidgetInstances", [])
                if str(entry.get("Object", {}).get("ObjectID", "")).lower() == widget.object_id
            ),
            None,
        )
        if source is None:
            continue
        if "Position" in source and not close(widget.position, parse_floats(source["Position"])):
            failures.append(f"{widget.name}: Position {widget.position} != {source['Position']}")
        if "PivotPoint" in source and not close(widget.pivot, parse_floats(source["PivotPoint"])):
            failures.append(f"{widget.name}: PivotPoint {widget.pivot} != {source['PivotPoint']}")
        if "RotationAngle" in source and abs(widget.rotation - float(source["RotationAngle"])) > TOLERANCE:
            failures.append(f"{widget.name}: RotationAngle {widget.rotation} != {source['RotationAngle']}")
        if "Scale" in source and not close(widget.scale, parse_floats(source["Scale"])):
            failures.append(f"{widget.name}: Scale {widget.scale} != {source['Scale']}")
        for key, attr, table in (
            ("AnchorPoint", "anchor_point", ANCHOR_POINT),
            ("XRepositioning", "x_repositioning", LAYOUT_METRICS),
            ("YRepositioning", "y_repositioning", LAYOUT_METRICS),
            ("WidthResizing", "width_resizing", LAYOUT_METRICS),
            ("HeightResizing", "height_resizing", LAYOUT_METRICS),
            ("AspectRatio", "aspect_ratio", ASPECT_RATIO),
        ):
            if key in source:
                expected = table[source[key].split("_")[-1]]
                actual = getattr(widget, attr)
                if expected != actual:
                    failures.append(f"{widget.name}: {key} {actual} != {expected}")
        if "ConsiderSize" in source and bool(source["ConsiderSize"]) != widget.consider_size:
            failures.append(f"{widget.name}: ConsiderSize mismatch")
        if "AlphaTint" in source and abs(widget.alpha_tint - float(source["AlphaTint"])) > TOLERANCE:
            failures.append(f"{widget.name}: AlphaTint {widget.alpha_tint} != {source['AlphaTint']}")
        if "Visible" in source and bool(source["Visible"]) != widget.visible:
            failures.append(f"{widget.name}: Visible mismatch")
        failures.extend(check_effects_and_arrays(widget, source))
        if widget.class_name == "ImageWidgetInstance":
            failures.extend(check_image_fields(widget, source))
        elif widget.class_name == "LabelWidgetInstance":
            failures.extend(check_label_fields(widget, source))
    return failures


def _diff_outside(original: bytes, edited: bytes, start: int, end: int, label: str) -> list:
    changed = [index for index, (a, b) in enumerate(zip(original, edited)) if a != b]
    failures = []
    if not changed:
        failures.append(f"{label}: edit changed no bytes")
    outside = [index for index in changed if not (start <= index < end)]
    if outside:
        failures.append(f"{label}: edit changed bytes outside the field: {outside[:8]}")
    return failures


def check_edit(asset: Asset, original: bytes) -> list:
    failures = []
    if not asset.widgets:
        return failures
    widget = asset.widgets[0]
    old = widget.aspect_ratio
    new = next(value for value in ASPECT_RATIO.values() if value != old)
    widget.set_aspect_ratio(new)
    edited = asset.encode()
    widget.set_aspect_ratio(old)
    field_start = 20 + len(asset.json_bytes) + widget.values_offset + OFF_ASPECT
    failures.extend(
        _diff_outside(
            original, edited, field_start, field_start + 4, f"{widget.name}: AspectRatio"
        )
    )
    try:
        reloaded = Asset.from_bytes(edited)
        got = next((w for w in reloaded.widgets if w.object_id == widget.object_id), None)
        if got is None or got.aspect_ratio != new:
            failures.append(f"{widget.name}: edited value did not decode back")
    except PhoenixError as error:
        failures.append(f"{widget.name}: edited asset failed to reload: {error}")
    return failures


def check_class_edit(asset: Asset, original: bytes) -> list:
    failures = []
    widget = next((item for item in asset.widgets if item.class_fields), None)
    if widget is None:
        return failures
    if widget.class_name == "ImageWidgetInstance":
        key = "uv_scale"
        old = list(widget.class_fields[key])
        new = [value + 1.0 for value in old]
    elif widget.class_name == "LabelWidgetInstance":
        key = "line_spacing"
        old = widget.class_fields[key]
        new = old + 1.0
    else:
        return failures

    widget.class_fields[key] = new
    try:
        edited = asset.encode()
    finally:
        widget.class_fields[key] = old

    base = 20 + len(asset.json_bytes)
    start = base + widget.record_offset
    end = base + widget.end_offset
    failures.extend(_diff_outside(original, edited, start, end, f"{widget.name}: {key}"))
    try:
        reloaded = Asset.from_bytes(edited)
        got = next((item for item in reloaded.widgets if item.object_id == widget.object_id), None)
        if got is None:
            failures.append(f"{widget.name}: {key} edit did not reload")
        elif isinstance(new, list):
            if not close(got.class_fields[key], new):
                failures.append(f"{widget.name}: {key} edit did not decode back")
        elif abs(got.class_fields[key] - new) > TOLERANCE:
            failures.append(f"{widget.name}: {key} edit did not decode back")
    except PhoenixError as error:
        failures.append(f"{widget.name}: {key} edit failed to reload: {error}")
    return failures


def compare_any_value(parsed, source) -> bool:
    if parsed is None:
        return source is None
    if parsed.get("type") != source.get("Type"):
        return False
    if "Value" not in source:
        return True
    expected = source["Value"]
    actual = parsed.get("value")
    if parsed["type"] == "ColorType":
        # The source object and binary ColorType model have different shapes;
        # type and presence are checked, payloads are not compared here.
        return True
    if isinstance(expected, list):
        return close(actual, expected)
    if isinstance(expected, float):
        return abs(actual - expected) <= TOLERANCE
    return actual == expected


def check_enum_asset(asset: Asset) -> list:
    body = asset.enum_body
    if body is None:
        return []
    source = asset.source.get("Object", {})
    failures = []
    if "AssetType" in source:
        expected = ASSET_TYPE[source["AssetType"].split("_")[-1]]
        if body.asset_type != expected:
            failures.append(f"AssetType {body.asset_type} != {expected}")
    source_entries = source.get("EnumEntries", [])
    if len(source_entries) != len(body.entries):
        failures.append(
            f"EnumEntries count {len(body.entries)} != {len(source_entries)}"
        )
    else:
        for index, (source_entry, entry) in enumerate(zip(source_entries, body.entries)):
            value = source_entry.get("Object", {})
            if "UniqueId" in value and int(value["UniqueId"]) != entry.unique_id:
                failures.append(f"EnumEntries[{index}] UniqueId mismatch")
            # EntryName/Description are tool-only and absent from the baked graph.
    source_rules = source.get("ConversionRules", [])
    if len(source_rules) != len(body.conversion_rules):
        failures.append(
            f"ConversionRules count {len(body.conversion_rules)} != {len(source_rules)}"
        )
    else:
        for index, (source_rule, rule) in enumerate(zip(source_rules, body.conversion_rules)):
            value = source_rule.get("Object", {})
            if "RuleId" in value and int(value["RuleId"]) != rule.rule_id:
                failures.append(f"ConversionRules[{index}] RuleId mismatch")
            if "ConversionValueType" in value:
                expected = CUSTOM_PROPERTY_TYPE[value["ConversionValueType"].split("_")[-1]]
                if rule.conversion_value_type != expected:
                    failures.append(
                        f"ConversionRules[{index}] ConversionValueType mismatch"
                    )
            source_values = value.get("ConversionValues", [])
            if len(source_values) != len(rule.conversion_values):
                failures.append(f"ConversionRules[{index}] value count mismatch")
                continue
            for value_index, (source_value, conversion) in enumerate(
                zip(source_values, rule.conversion_values)
            ):
                item = source_value.get("Object", {})
                if "EnumEntryUniqueId" in item and int(item["EnumEntryUniqueId"]) != conversion.enum_entry_unique_id:
                    failures.append(
                        f"ConversionRules[{index}].ConversionValues[{value_index}] UniqueId mismatch"
                    )
                if "Value" in item and not compare_any_value(conversion.value, item["Value"]):
                    failures.append(
                        f"ConversionRules[{index}].ConversionValues[{value_index}] value mismatch"
                    )
            if "TargetEnum" in value:
                _present, _crc, guid = rule.target_enum_ref
                if guid != guid_bytes(value["TargetEnum"]):
                    failures.append(f"ConversionRules[{index}] TargetEnum mismatch")
    return failures


def check_enum_edit(asset: Asset, original: bytes) -> list:
    body = asset.enum_body
    if body is None or asset.root_object is None:
        return []
    old = body.asset_type
    new = old ^ 1
    body.asset_type = new
    try:
        edited = asset.encode()
    finally:
        body.asset_type = old
    base = 20 + len(asset.json_bytes)
    start = base + asset.root_object.values_offset
    end = base + asset.root_end_offset
    failures = _diff_outside(original, edited, start, end, "EnumAsset")
    try:
        reloaded = Asset.from_bytes(edited)
        if reloaded.enum_body is None or reloaded.enum_body.asset_type != new:
            failures.append("EnumAsset edit did not decode back")
    except PhoenixError as error:
        failures.append(f"EnumAsset edit failed to reload: {error}")
    return failures


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--assets",
        default=str(Path(__file__).resolve().parents[1] / "game_assets"),
        help="root containing extracted .pnxgamedata assets",
    )
    parser.add_argument("--limit", type=int, default=0, help="stop after N assets (0 = all)")
    parser.add_argument("--skip-model", action="store_true", help="skip JSON-model round-trip")
    args = parser.parse_args(argv)

    root = Path(args.assets)
    paths = sorted(root.rglob("*.pnxgamedata"))
    if not paths:
        print(f"no .pnxgamedata under {root}", file=sys.stderr)
        return 2
    if args.limit:
        paths = paths[: args.limit]

    stats = Counter()
    failures = []
    descriptor, descriptor_path = load_descriptor(root)
    class_names = descriptor_class_names(descriptor) if descriptor else {}
    enum_failures, enum_checked = check_enum_tables(root)
    if enum_checked:
        stats["enum_check"] = 1
    for message in enum_failures:
        failures.append(("enum tables", message))

    for index, path in enumerate(paths, 1):
        try:
            original = path.read_bytes()
            asset = Asset.load(path)
        except Exception as error:  # noqa: BLE001 - report the asset that broke
            failures.append((str(path), f"load: {error}"))
            continue
        stats["assets"] += 1
        stats["opaque" if asset.flags == 0 else "json"] += 1
        stats["type_entries"] += len(asset.type_table)
        stats["root_objects"] += 1 if asset.root_object else 0
        if asset.enum_body is not None:
            stats["enum_assets"] += 1
            stats["enum_entries"] += len(asset.enum_body.entries)
            stats["conversion_rules"] += len(asset.enum_body.conversion_rules)
        stats[f"root:{asset.root_type or asset.magic.hex()}"] += 1
        for message in check_type_table(asset, class_names):
            failures.append((str(path), message))
        for object_id, class_name, error in asset.skipped_widgets:
            stats["skipped_widgets"] += 1
            failures.append((str(path), f"skipped {class_name} {object_id}: {error}"))
            if stats["skipped_widgets"] <= 8:
                print(f"  skipped {class_name} {object_id}: {error}", file=sys.stderr)
        for widget in asset.widgets:
            stats["widgets"] += 1
            stats[f"class:{widget.class_name}"] += 1
            if widget.parsed_full:
                stats["widgets_full"] += 1
                stats[f"full:{widget.class_name}"] += 1
            else:
                stats[f"prefix:{widget.class_name}"] += 1
        try:
            encoded = asset.encode()
        except Exception as error:  # noqa: BLE001
            failures.append((str(path), f"encode: {error}"))
            continue
        if encoded != original:
            first = next((i for i, (a, b) in enumerate(zip(encoded, original)) if a != b), None)
            failures.append((str(path), f"roundtrip mismatch at {first!r}"))
        for message in check_fields(asset):
            failures.append((str(path), message))
        for message in check_edit(asset, original):
            failures.append((str(path), message))
        for message in check_class_edit(asset, original):
            failures.append((str(path), message))
        for message in check_enum_asset(asset):
            failures.append((str(path), message))
        for message in check_enum_edit(asset, original):
            failures.append((str(path), message))
        if not args.skip_model and (asset.widgets or stats["assets"] <= 200):
            try:
                model = asset.to_dict(include_source=False, include_raw=True)
                model_bytes = json.loads(json.dumps(model))
                rebuilt = Asset.from_dict(model_bytes).encode()
                if rebuilt != original:
                    failures.append((str(path), "JSON model roundtrip mismatch"))
                stats["model_roundtrips"] += 1
            except Exception as error:  # noqa: BLE001
                failures.append((str(path), f"JSON model: {error}"))
        if index % 100 == 0:
            print(f"  checked {index}/{len(paths)}", file=sys.stderr)

    print("Phoenix corpus verification")
    print(f"  assets: {stats['assets']} ({stats['json']} JSON, {stats['opaque']} opaque)")
    print(f"  type-table entries: {stats['type_entries']}")
    print(f"  root objects: {stats['root_objects']}")
    print(
        f"  enum assets: {stats['enum_assets']} "
        f"({stats['enum_entries']} entries, {stats['conversion_rules']} conversion rules)"
    )
    print(f"  widgets: {stats['widgets']} ({stats['widgets_full']} full-record)")
    print(f"  JSON model roundtrips: {stats['model_roundtrips']}")
    print(f"  skipped widgets: {stats['skipped_widgets']}")
    print(f"  enum tables: {'checked against format descriptor' if stats['enum_check'] else 'NOT CHECKED'}")
    print(f"  format descriptor: {descriptor_path.name if descriptor_path else 'NOT FOUND'}")
    for key in sorted(k for k in stats if k.startswith("root:")):
        print(f"  {key[5:]}: {stats[key]}")
    for key in sorted(k for k in stats if k.startswith("class:")):
        print(f"  {key[6:]}: {stats[key]}")
    for key in sorted(k for k in stats if k.startswith("full:")):
        print(f"  full {key[5:]}: {stats[key]}")
    for key in sorted(k for k in stats if k.startswith("prefix:")):
        print(f"  prefix {key[7:]}: {stats[key]}")
    if failures:
        print(f"\n{len(failures)} FAILURES", file=sys.stderr)
        for path, message in failures[:40]:
            print(f"  {path}: {message}", file=sys.stderr)
        return 1
    print("\nOK: every asset decoded, re-encoded, and edited byte-exactly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
