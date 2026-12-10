#!/usr/bin/env python3
"""Local-only check that every rule changes the field its header documents.

The golden runner proves a rule still matches the retail asset page. This test
proves the bytes it changes belong to the named widget and field: it reads the
``# <widget> [<class>]`` header plus either
``# aspect_ratio: <old> -> <new>`` or
``# scale: [<old>] -> [<new>]``, applies the rule to the full asset, reloads it,
and requires the parsed widget to change exactly that way. Rules with neither
field header are skipped.

Without ./game_assets this skips, so public CI needs no game data.
"""
import argparse
import json
import struct
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))

from phoenix import ASPECT_RATIO, Asset, enum_name  # noqa: E402
from phoenix.schema import OFF_ASPECT, OFF_SCALE  # noqa: E402
from rule_format import parse_rule  # noqa: E402

PAGE_SIZE = 65536
DEFAULT_ASSETS = ROOT / "game_assets"
DEFAULT_RULES = ROOT / "patches"
DEFAULT_METADATA = TESTS / "data" / "golden"


def _parse_scale_vector(text: str):
    parts = [float(part) for part in text.strip().strip("[]").split(",") if part.strip()]
    if len(parts) == 1:
        parts *= 3
    if len(parts) != 3:
        raise ValueError(f"scale vector needs one or three values: {text!r}")
    return tuple(parts)


def parse_header(text: str):
    """Return (widget, class_name, aspect, scale) from a generated rule header."""
    lines = [line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("#")]
    if not lines:
        raise ValueError("no comment header")
    first = lines[0]
    widget, _, rest = first.partition(" [")
    class_name = rest.rstrip("]")
    aspect = None
    scale = None
    for line in lines:
        if line.startswith("aspect_ratio:"):
            old, new = (part.strip() for part in line.split(":", 1)[1].split("->"))
            aspect = (old, new)
        elif line.startswith("scale:"):
            old, new = (part.strip() for part in line.split(":", 1)[1].split("->"))
            scale = (_parse_scale_vector(old), _parse_scale_vector(new))
    return widget, class_name, aspect, scale


def asset_path(assets: Path, metadata: dict) -> Path:
    path = assets / metadata["asset"]
    if not path.is_file() and (assets / "assets" / metadata["asset"]).is_file():
        path = assets / "assets" / metadata["asset"]
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--assets", default=str(DEFAULT_ASSETS))
    ap.add_argument("--rules-dir", default=str(DEFAULT_RULES))
    ap.add_argument("--metadata-dir", default=str(DEFAULT_METADATA))
    args = ap.parse_args()

    assets = Path(args.assets)
    if not assets.is_dir():
        if args.assets != str(DEFAULT_ASSETS):
            print(f"error: assets root not found: {assets}", file=sys.stderr)
            return 2
        print(f"SKIP: no extracted asset tree at {assets}")
        return 0

    rule_paths = sorted(Path(args.rules_dir).glob("*.rule"))
    if not rule_paths:
        print(f"error: no .rule files in {args.rules_dir}", file=sys.stderr)
        return 2

    failures = 0
    checked = 0
    for rule_path in rule_paths:
        name = rule_path.stem
        meta_path = Path(args.metadata_dir) / f"{name}.json"
        if not meta_path.is_file():
            print(f"FAIL: {name}: no metadata {meta_path}", file=sys.stderr)
            failures += 1
            continue
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
        try:
            widget_name, class_name, aspect, scale = parse_header(
                rule_path.read_text(encoding="utf-8")
            )
        except ValueError as error:
            print(f"FAIL: {name}: {error}", file=sys.stderr)
            failures += 1
            continue
        if aspect is None and scale is None:
            print(f"  {name}: no aspect_ratio or scale header, skipped")
            continue

        path = asset_path(assets, metadata)
        if not path.is_file():
            print(f"FAIL: {name}: asset not found: {path}", file=sys.stderr)
            failures += 1
            continue
        data = path.read_bytes()
        find, replace, _page_len, page_off = parse_rule(rule_path)
        absolute = int(metadata["chunk"]) * PAGE_SIZE + page_off
        if data[absolute : absolute + len(find)] != find:
            print(f"FAIL: {name}: find is not at chunk/page offset", file=sys.stderr)
            failures += 1
            continue

        asset = Asset.load(path)
        try:
            widget = asset.widget(widget_name)
        except KeyError:
            print(f"FAIL: {name}: widget {widget_name!r} not found", file=sys.stderr)
            failures += 1
            continue
        if class_name and widget.class_name != class_name:
            print(
                f"FAIL: {name}: {widget_name} is {widget.class_name}, header says {class_name}",
                file=sys.stderr,
            )
            failures += 1
            continue

        if aspect is not None:
            old_name, new_name = aspect
            if old_name not in ASPECT_RATIO or new_name not in ASPECT_RATIO:
                print(f"FAIL: {name}: unknown aspect {old_name} -> {new_name}", file=sys.stderr)
                failures += 1
                continue
            old, new = ASPECT_RATIO[old_name], ASPECT_RATIO[new_name]
            if enum_name(ASPECT_RATIO, widget.aspect_ratio) != old_name:
                print(
                    f"FAIL: {name}: {widget_name} aspect is "
                    f"{enum_name(ASPECT_RATIO, widget.aspect_ratio)}, expected {old_name}",
                    file=sys.stderr,
                )
                failures += 1
                continue
            field_name = "aspect"
            field_label = f"{old_name} -> {new_name}"
            index = widget.values_offset + OFF_ASPECT - widget.record_offset
            allowed_bytes = 4
            if len(find) != index + 4:
                print(f"FAIL: {name}: anchor does not end at AspectRatio", file=sys.stderr)
                failures += 1
                continue
            if find[:index] != replace[:index] or find[index + 4 :] != replace[index + 4 :]:
                print(f"FAIL: {name}: replace changes bytes outside AspectRatio", file=sys.stderr)
                failures += 1
                continue
            if struct.unpack_from("<I", find, index)[0] != old:
                print(f"FAIL: {name}: find does not hold {old_name}", file=sys.stderr)
                failures += 1
                continue
            if struct.unpack_from("<I", replace, index)[0] != new:
                print(f"FAIL: {name}: replace does not hold {new_name}", file=sys.stderr)
                failures += 1
                continue
        else:
            old_vec, new_vec = scale
            if any(abs(a - b) > 1e-6 for a, b in zip(widget.scale, old_vec)):
                print(
                    f"FAIL: {name}: {widget_name} scale is {widget.scale}, expected {list(old_vec)}",
                    file=sys.stderr,
                )
                failures += 1
                continue
            field_name = "scale"
            field_label = f"{list(old_vec)} -> {list(new_vec)}"
            index = widget.values_offset + OFF_SCALE - widget.record_offset
            allowed_bytes = 12
            anchor_end = widget.values_offset + OFF_ASPECT + 4 - widget.record_offset
            if len(find) != anchor_end:
                print(f"FAIL: {name}: anchor does not end at AspectRatio", file=sys.stderr)
                failures += 1
                continue
            if find[:index] != replace[:index] or find[index + 12 :] != replace[index + 12 :]:
                print(f"FAIL: {name}: replace changes bytes outside Scale", file=sys.stderr)
                failures += 1
                continue
            find_vec = struct.unpack_from("<3f", find, index)
            replace_vec = struct.unpack_from("<3f", replace, index)
            if any(abs(a - b) > 1e-6 for a, b in zip(find_vec, old_vec)):
                print(f"FAIL: {name}: find does not hold scale {list(old_vec)}", file=sys.stderr)
                failures += 1
                continue
            if any(abs(a - b) > 1e-6 for a, b in zip(replace_vec, new_vec)):
                print(f"FAIL: {name}: replace does not hold scale {list(new_vec)}", file=sys.stderr)
                failures += 1
                continue

        patched = data[:absolute] + replace + data[absolute + len(find) :]
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / "patched.pnxgamedata"
            out.write_bytes(patched)
            edited = Asset.load(out)
        try:
            edited_widget = edited.widget(widget_name)
        except KeyError:
            edited_widget = None
        if edited_widget is None:
            print(f"FAIL: {name}: patched asset lost {widget_name}", file=sys.stderr)
            failures += 1
            continue
        if field_name == "aspect":
            got = enum_name(ASPECT_RATIO, edited_widget.aspect_ratio)
            if got != new_name:
                print(f"FAIL: {name}: patched {widget_name} aspect is {got}, expected {new_name}", file=sys.stderr)
                failures += 1
                continue
        else:
            if any(abs(a - b) > 1e-6 for a, b in zip(edited_widget.scale, new_vec)):
                print(
                    f"FAIL: {name}: patched {widget_name} scale is {edited_widget.scale}, "
                    f"expected {list(new_vec)}",
                    file=sys.stderr,
                )
                failures += 1
                continue

        start = int(metadata["chunk"]) * PAGE_SIZE
        size = int(metadata["page"]["size"])
        page = data[start : start + size]
        patched_page = patched[start : start + size]
        changed = [i for i, (a, b) in enumerate(zip(page, patched_page)) if a != b]
        allowed = {page_off + index + offset for offset in range(allowed_bytes)}
        if not changed or not set(changed) <= allowed:
            print(f"FAIL: {name}: page changed outside the {field_name} field: {changed[:8]}", file=sys.stderr)
            failures += 1
            continue

        checked += 1
        print(f"  {name}: {widget_name} {field_label}")

    if failures:
        print(f"FAILED: {failures} rule(s)", file=sys.stderr)
        return 1
    print(f"OK: {checked} rule(s) change their documented field")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
