#!/usr/bin/env python3
"""Command-line interface for Snowdrop Phoenix baked game data (``.pnxgamedata``).

The format library is the ``phoenix`` package in ``tools/phoenix/``; this
script only wires argparse to it. Commands: list, dump, patch, rule, roundtrip.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from phoenix import (
    ANCHOR_POINT,
    ASPECT_RATIO,
    Asset,
    LAYOUT_METRICS,
    enum_name,
    make_rule,
)


# --------------------------------------------------------------------------
# CLI helpers
# --------------------------------------------------------------------------


def _print_widget_line(widget, prefix: str = "") -> None:
    print(
        f"  {prefix}{widget.name or widget.object_id} [{widget.class_name}] "
        f"scale={widget.scale} anchor={enum_name(ANCHOR_POINT, widget.anchor_point)} "
        f"xrep={enum_name(LAYOUT_METRICS, widget.x_repositioning)} "
        f"yrep={enum_name(LAYOUT_METRICS, widget.y_repositioning)} "
        f"wres={enum_name(LAYOUT_METRICS, widget.width_resizing)} "
        f"hres={enum_name(LAYOUT_METRICS, widget.height_resizing)} "
        f"aspect={enum_name(ASPECT_RATIO, widget.aspect_ratio)}"
    )


def _print_widgets(asset: Asset) -> None:
    print(f"{asset.path} ({asset.root_type})")
    for widget in asset.widgets:
        _print_widget_line(widget)
    for widget in asset.group_widgets:
        _print_widget_line(widget, "[group] ")


def _add_layout_edits(parser: argparse.ArgumentParser) -> None:
    """Add the prefix-field edit flags shared by patch and rule."""
    parser.add_argument(
        "--scale", type=float, nargs="+", metavar="FLOAT", help="one or three floats"
    )
    for flag, enum_name, table in (
        ("--aspect-ratio", "ASPECT_RATIO", ASPECT_RATIO),
        ("--anchor-point", "ANCHOR_POINT", ANCHOR_POINT),
        ("--x-repositioning", "LAYOUT_METRICS", LAYOUT_METRICS),
        ("--y-repositioning", "LAYOUT_METRICS", LAYOUT_METRICS),
        ("--width-resizing", "LAYOUT_METRICS", LAYOUT_METRICS),
        ("--height-resizing", "LAYOUT_METRICS", LAYOUT_METRICS),
    ):
        parser.add_argument(flag, metavar=enum_name, help="one of: " + ", ".join(table))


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
    _add_layout_edits(p_patch)
    p_patch.add_argument("--alpha-tint", type=float, metavar="FLOAT", help="float")
    p_patch.add_argument(
        "--visible", type=int, choices=(0, 1), metavar="INT", help="integer 0 or 1"
    )

    p_round = sub.add_parser("roundtrip", help="verify decode -> encode is byte-identical")
    p_round.add_argument("asset")
    p_round.add_argument("-o", "--output")

    p_rule = sub.add_parser("rule", help="emit an asset patch .rule for a widget edit")
    p_rule.add_argument("asset")
    p_rule.add_argument("--widget", required=True)
    p_rule.add_argument("-o", "--output")
    _add_layout_edits(p_rule)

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
