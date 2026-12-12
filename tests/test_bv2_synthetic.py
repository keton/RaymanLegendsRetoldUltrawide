#!/usr/bin/env python3
"""Synthetic FFBV2 library test. No game data required.

Builds a tiny valid FFBV2 asset in memory, then checks pool parsing, typed
records, same-size patching, reparsing, rule emission, and scalar codecs.
Run by build.sh/CI.
"""
import base64
import struct
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

from bv2 import (  # noqa: E402
    Layout,
    Patch,
    PatchError,
    Rule,
    apply_patches,
    object_properties,
    parse_values,
    plan_string_patch,
    plan_token_patch,
    decode_inline_float_token,
    decode_low_tag_varint32,
    decode_varuint32,
    encode_inline_float_token,
    encode_low_tag_varint32,
    encode_varuint32,
    verify_patch,
)
from rule_format import parse_rule  # noqa: E402

failures = []


def check(ok, message):
    if not ok:
        failures.append(message)


def raw_float(value: float) -> bytes:
    return b"\x03" + struct.pack("<f", value)


def make_asset() -> bytes:
    strings = [
        "type",
        "native:Constant",
        "value",
        "valueType",
        "File Path",
        "old",
        "new",
    ]
    # One container value: [array_count=0, pair_count=3, keys, values].
    tokens = [0, 3, 2, 18, 26, 14, 46, 38]
    root_token = 15  # value reference 0
    out = bytearray(b"\xffBV2")
    for value in (4, len(strings), 1, 0, len(tokens), root_token):
        out += encode_varuint32(value)
    for text in strings:
        out += encode_varuint32(len(text) << 1)
    for text in strings:
        out += text.encode("ascii") + b"\x00"
    for token in tokens:
        out += encode_low_tag_varint32(token)
    out += encode_varuint32(0)  # container type token
    return bytes(out)


def main() -> int:
    # Scalar codec round-trips.
    for value in (0, 1, 0x3F, 0x40, 0x3FFF, 0x4000, 0xFFFFFFFF):
        encoded = encode_varuint32(value)
        decoded, end = decode_varuint32(encoded)
        check(decoded == value and end == len(encoded), f"varuint {value}")
    for value in (-0x20, -1, 0, 1, 0x1F, 0x20, -0x2000, 0x1FFF, 0x2000):
        encoded = encode_low_tag_varint32(value)
        decoded, end = decode_low_tag_varint32(encoded)
        check(decoded == value and end == len(encoded), f"vartag {value}")
    for value in (0.5, 1.0, -1.5, 0.125):
        token = encode_inline_float_token(value)
        check(
            abs(decode_inline_float_token(token) - value) < 1e-6,
            f"inline float {value}",
        )

    data = make_asset()
    layout = Layout.parse_bytes(data, "<synthetic>")
    check(layout.version == 4, "version")
    check(layout.strings[0] == "type", "strings")
    check(layout.integer_count == 8, "integer count")
    check(layout.descriptors[0].value == 0, "container type token")

    values = parse_values(layout)
    check(len(values) == 1 and values[0].is_container, "value table")
    properties = object_properties(layout, values[0])
    check(properties.get("type") == 14, "node type token")
    check(properties.get("value") == 46, "constant value token")

    patch, changes = plan_string_patch(
        layout, "native:Constant", "value", ["old"], "new"
    )
    check(len(changes) == 1, "string change")
    patched = apply_patches(layout, [patch])
    verify_patch(layout, patched, [patch])
    reparsed = Layout.parse_bytes(patched, "<patched>")
    check(
        object_properties(reparsed, parse_values(reparsed)[0])["value"] == 54,
        "patched string token",
    )

    token_patch, token_changes = plan_token_patch(layout, {5: 22}, min_size=8)
    token_patched = apply_patches(layout, [token_patch])
    verify_patch(layout, token_patched, [token_patch])
    token_reparsed = Layout.parse_bytes(token_patched, "<token-patched>")
    check(
        len(token_changes) == 1
        and token_reparsed.integers[5].value == 22,
        "token patch",
    )

    anchor = layout.integers[0].encoding
    replacement = encode_low_tag_varint32(1)
    try:
        Patch.create(layout, anchor, replacement)
    except PatchError:
        pass
    else:
        failures.append("missing anchor accepted")

    with tempfile.TemporaryDirectory() as directory:
        rule_path = Path(directory) / "synthetic.rule"
        Rule(
            name="synthetic",
            find=patch.find,
            replace=patch.replace,
            page_len=layout.page_len,
            offset=patch.offset,
            comments=["synthetic"],
        ).write(rule_path)
        find, replace, page_len, page_off = parse_rule(rule_path)
        check(find == patch.find, "rule find")
        check(replace == patch.replace, "rule replace")
        check(page_len == len(data) and page_off == patch.offset, "rule page gate")
        check(base64.b64encode(find).decode() in rule_path.read_text(), "rule base64")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1
    print("OK: bv2 synthetic")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
