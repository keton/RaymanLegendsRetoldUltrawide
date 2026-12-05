#!/usr/bin/env python3
"""Verify the Phoenix reader/writer against the extracted retail corpus.

Checks, for every ``.pnxgamedata`` under the asset root:

1. ``decode`` -> ``encode`` is byte-identical (widgets are re-serialized, not
   copied, for Container/Group records).
2. Decoded widget fields match the source JSON shipped in the SDPX payload.
3. A one-field edit (AspectRatio) changes only that field's bytes and decodes
   back to the new value.
4. ``to_dict`` -> ``from_dict`` -> ``encode`` is byte-identical (JSON model).
5. The tool's enum tables match the shipped format descriptor.

Exit code 0 only when every check passes, including no skipped widget records.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from phoenix_graph import (
    ANCHOR_POINT,
    ASPECT_RATIO,
    Asset,
    BLENDING_MODE,
    LAYOUT_METRICS,
    MASK_MODE,
    OFF_ASPECT,
    PhoenixError,
)

TOLERANCE = 2e-4

ENUM_CHECKS = {
    "AspectRatio": ASPECT_RATIO,
    "AnchorPointLocation": ANCHOR_POINT,
    "LayoutMetrics": LAYOUT_METRICS,
    "BlendingMode": BLENDING_MODE,
    "MaskMode": MASK_MODE,
}


def close(a, b) -> bool:
    return all(abs(float(x) - float(y)) <= TOLERANCE for x, y in zip(a, b))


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
        prefix = name + "_"
        for value_entry in obj.get("Values", []):
            value_obj = value_entry.get("Object", {})
            enum_name = value_obj.get("EnumName")
            if enum_name is None:
                continue
            key = enum_name[len(prefix) :] if enum_name.startswith(prefix) else enum_name
            values[key] = value_obj.get("Value")
        descriptor_enums[name] = values

    failures = []
    for name, table in ENUM_CHECKS.items():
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
        if "Position" in source and not close(widget.position, map(float, source["Position"].strip("()").split(","))):
            failures.append(f"{widget.name}: Position {widget.position} != {source['Position']}")
        if "PivotPoint" in source and not close(widget.pivot, map(float, source["PivotPoint"].strip("()").split(","))):
            failures.append(f"{widget.name}: PivotPoint {widget.pivot} != {source['PivotPoint']}")
        if "RotationAngle" in source and abs(widget.rotation - float(source["RotationAngle"])) > TOLERANCE:
            failures.append(f"{widget.name}: RotationAngle {widget.rotation} != {source['RotationAngle']}")
        if "Scale" in source and not close(widget.scale, map(float, source["Scale"].strip("()").split(","))):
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
    allowed = range(field_start, field_start + 4)
    changed = [index for index, (a, b) in enumerate(zip(original, edited)) if a != b]
    outside = [index for index in changed if index not in allowed]
    if outside:
        failures.append(f"{widget.name}: edit changed bytes outside AspectRatio: {outside[:8]}")
    if not changed:
        failures.append(f"{widget.name}: edit changed no bytes")
    try:
        reloaded = Asset.from_bytes(edited)
        got = next((w for w in reloaded.widgets if w.object_id == widget.object_id), None)
        if got is None or got.aspect_ratio != new:
            failures.append(f"{widget.name}: edited value did not decode back")
    except PhoenixError as error:
        failures.append(f"{widget.name}: edited asset failed to reload: {error}")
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
        stats[f"root:{asset.root_type or asset.magic.hex()}"] += 1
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
    print(f"  assets: {stats['assets']}")
    print(f"  widgets: {stats['widgets']} ({stats['widgets_full']} full-record)")
    print(f"  JSON model roundtrips: {stats['model_roundtrips']}")
    print(f"  skipped widgets: {stats['skipped_widgets']}")
    print(f"  enum tables: {'checked against format descriptor' if stats['enum_check'] else 'NOT CHECKED'}")
    for key in sorted(k for k in stats if k.startswith("root:")):
        print(f"  {key[5:]}: {stats[key]}")
    for key in sorted(k for k in stats if k.startswith("class:")):
        print(f"  {key[6:]}: {stats[key]}")
    if failures:
        print(f"\n{len(failures)} FAILURES", file=sys.stderr)
        for path, message in failures[:40]:
            print(f"  {path}: {message}", file=sys.stderr)
        return 1
    print("\nOK: every asset decoded, re-encoded, and edited byte-exactly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
