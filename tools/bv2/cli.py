"""Command-line access to the BV2 library."""
from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path

from .layout import BV2Error, Layout
from .patch import Patch, PatchError, apply_patches, verify_patch
from .rule import Rule
from .values import (
    object_properties,
    parse_values,
    plan_string_patch,
    resolve_token,
    scalar_floats,
)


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


def cmd_values(args: argparse.Namespace) -> int:
    layout = _load(args.asset)
    payload = []
    for value in parse_values(layout):
        item = {
            "index": value.index,
            "type": value.type,
            "flag": value.flag,
            "container": value.is_container,
        }
        if value.is_container:
            item["array"] = [resolve_token(layout, token) for token in value.array_tokens()]
            item["pairs"] = [
                {"key": resolve_token(layout, key), "value": resolve_token(layout, token)}
                for key, token in value.pairs()
            ]
        else:
            item["tokens"] = [resolve_token(layout, token) for token in value.tokens]
            floats = scalar_floats(layout, value)
            if floats:
                item["floats"] = list(floats)
        if args.type:
            properties = object_properties(layout, value)
            kind = properties.get("type")
            if kind is None or resolve_token(layout, kind) != args.type:
                continue
        payload.append(item)
    print(json.dumps(payload, indent=2))
    return 0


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


def cmd_set_string(args: argparse.Namespace) -> int:
    layout = _load(args.asset)
    try:
        patch, changes = plan_string_patch(
            layout, args.type, args.key, args.from_, args.to
        )
        patched = apply_patches(layout, [patch])
        verify_patch(layout, patched, [patch])
        reparsed = Layout.parse_bytes(patched, layout.path + " (patched)")
        for change in changes:
            token = reparsed.integers[change.token_index].value
            if resolve_token(reparsed, token) != args.to:
                raise PatchError(f"patched token {change.token_index} does not read back")
    except (BV2Error, PatchError, ValueError) as error:
        raise SystemExit(f"patch rejected: {error}") from error
    if args.out:
        Path(args.out).write_bytes(patched)
        print(f"wrote {args.out}")
    if args.rule:
        name = args.name or Path(args.rule).stem
        comments = args.comment or [
            f"{args.type}.{args.key}: {', '.join(args.from_)} -> {args.to!r}",
            f"page: len={layout.page_len} off={patch.offset}",
        ]
        Rule(
            name=name,
            find=patch.find,
            replace=patch.replace,
            page_len=layout.page_len,
            offset=patch.offset,
            comments=comments,
        ).write(args.rule)
        print(f"wrote {args.rule} (page={layout.page_len}, offset {patch.offset})")
    summary = {
        "find": patch.find.hex(" "),
        "replace": patch.replace.hex(" "),
        "offset": patch.offset,
        "changes": [dataclasses.asdict(change) for change in changes],
    }
    print(json.dumps(summary, indent=2))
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

    values = sub.add_parser("values", help="print the decoded value table")
    values.add_argument("asset")
    values.add_argument("--type", help="only values whose type property matches")
    values.set_defaults(func=cmd_values)

    set_string = sub.add_parser(
        "set-string", help="patch string-valued properties and emit a .rule"
    )
    set_string.add_argument("asset")
    set_string.add_argument("--type", default="native:Constant")
    set_string.add_argument("--key", default="value")
    set_string.add_argument("--from", dest="from_", action="append", required=True)
    set_string.add_argument("--to", required=True)
    set_string.add_argument("--out")
    set_string.add_argument("--rule")
    set_string.add_argument("--name")
    set_string.add_argument("--comment", action="append")
    set_string.set_defaults(func=cmd_set_string)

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
    if args.command == "set-string" and not (args.out or args.rule):
        parser.error("set-string: pass --out and/or --rule")
    try:
        return args.func(args)
    except BrokenPipeError:
        return 0
