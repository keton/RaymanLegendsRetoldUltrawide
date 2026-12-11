"""Command-line access to the BV2 library."""
from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path

from .layout import BV2Error, Layout
from .patch import Patch, PatchError, apply_patches, verify_patch
from .rule import Rule


def _parse_hex(value: str) -> bytes:
    try:
        data = bytes.fromhex(value.replace(" ", ""))
    except ValueError as error:
        raise SystemExit(f"bad hex: {error}") from error
    if not data:
        raise SystemExit("hex value is empty")
    return data


def _load(path: str) -> Layout:
    try:
        return Layout.parse_file(path)
    except (OSError, BV2Error) as error:
        raise SystemExit(str(error)) from error


def _record_dict(record) -> dict:
    payload = dataclasses.asdict(record)
    payload["encoding"] = record.encoding.hex(" ")
    return payload


def cmd_inspect(args: argparse.Namespace) -> int:
    layout = _load(args.asset)
    print(json.dumps(layout.summary(), indent=2))
    return 0


def cmd_layout(args: argparse.Namespace) -> int:
    layout = _load(args.asset)
    payload = layout.summary()
    payload["strings"] = layout.strings
    if args.records:
        payload["integers"] = [_record_dict(r) for r in layout.integers]
        payload["descriptors"] = [_record_dict(r) for r in layout.descriptors]
    print(json.dumps(payload, indent=2))
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    layout = _load(args.asset)
    needle = _parse_hex(args.hex) if args.hex else args.string.encode("utf-8")
    offsets = layout.find_all(needle)
    print(json.dumps({"needle": needle.hex(" "), "offsets": offsets}))
    return 0 if offsets else 1


def cmd_patch(args: argparse.Namespace) -> int:
    layout = _load(args.asset)
    find = _parse_hex(args.find)
    replace = _parse_hex(args.replace)
    try:
        patch = Patch.create(layout, find, replace)
        patched = apply_patches(layout, [patch])
        verify_patch(layout, patched, [patch])
    except PatchError as error:
        raise SystemExit(f"patch rejected: {error}") from error
    out = Path(args.out) if args.out else Path(args.asset + ".patched")
    out.write_bytes(patched)
    print(f"wrote {out} (offset {patch.offset})")
    return 0


def cmd_rule(args: argparse.Namespace) -> int:
    layout = _load(args.asset)
    find = _parse_hex(args.find)
    replace = _parse_hex(args.replace)
    try:
        patch = Patch.create(layout, find, replace)
        rule = Rule(
            name=args.name,
            find=patch.find,
            replace=patch.replace,
            page_len=layout.page_len,
            offset=patch.offset,
            comments=args.comment or [args.name],
        )
        rule.write(args.out)
    except (PatchError, ValueError) as error:
        raise SystemExit(f"rule rejected: {error}") from error
    print(f"wrote {args.out} (page={layout.page_len}, offset {patch.offset})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bv2")
    sub = parser.add_subparsers(dest="command", required=True)

    inspect = sub.add_parser("inspect", help="print the pool layout summary")
    inspect.add_argument("asset")
    inspect.set_defaults(func=cmd_inspect)

    layout = sub.add_parser("layout", help="print strings and pool records")
    layout.add_argument("asset")
    layout.add_argument("--records", action="store_true")
    layout.set_defaults(func=cmd_layout)

    find = sub.add_parser("find", help="find a byte or ASCII string")
    find.add_argument("asset")
    find.add_argument("--hex")
    find.add_argument("--string")
    find.set_defaults(func=cmd_find)

    patch = sub.add_parser("patch", help="apply and verify a same-size patch")
    patch.add_argument("asset")
    patch.add_argument("--find", required=True)
    patch.add_argument("--replace", required=True)
    patch.add_argument("--out")
    patch.set_defaults(func=cmd_patch)

    rule = sub.add_parser("rule", help="emit a .rule from a same-size patch")
    rule.add_argument("asset")
    rule.add_argument("--find", required=True)
    rule.add_argument("--replace", required=True)
    rule.add_argument("--name", required=True)
    rule.add_argument("--out", required=True)
    rule.add_argument("--comment", action="append")
    rule.set_defaults(func=cmd_rule)

    args = parser.parse_args(argv)
    if args.command == "find" and bool(args.hex) == bool(args.string):
        parser.error("find: pass exactly one of --hex or --string")
    try:
        return args.func(args)
    except BrokenPipeError:
        return 0
