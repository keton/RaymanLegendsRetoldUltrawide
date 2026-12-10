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
    strings = ["test", "Bar Size"]
    integers = [raw_float(1.0), raw_float(0.0), encode_low_tag_varint32(2)]
    out = bytearray(b"\xffBV2")
    for value in (4, len(strings), 1, 0, len(integers), 0):
        out += encode_varuint32(value)
    for text in strings:
        out += encode_varuint32(len(text) << 1)
    for text in strings:
        out += text.encode("ascii") + b"\x00"
    for record in integers:
        out += record
    out += encode_varuint32(18)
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
    check(layout.strings == ["test", "Bar Size"], "strings")
    check(layout.integer_count == 3, "integer count")
    check(layout.integers[0].kind == "raw", "raw kind")
    check(layout.integers[0].raw_f32 == 1.0, "raw float")
    check(layout.integers[2].kind == "string", "string kind")
    check(layout.integers[2].string == "test", "string value")
    check(layout.descriptors[0].value == 18, "descriptor")

    anchor = layout.integers[0].encoding
    replacement = raw_float(0.5)
    patch = Patch.create(layout, anchor, replacement)
    patched = apply_patches(layout, [patch])
    verify_patch(layout, patched, [patch])
    reparsed = Layout.parse_bytes(patched, "<patched>")
    check(reparsed.integers[0].raw_f32 == 0.5, "patched float")

    try:
        Patch.create(layout, anchor, replacement + b"\x00")
    except PatchError:
        pass
    else:
        failures.append("size mismatch accepted")

    try:
        Patch.create(layout, b"\x00\x00", b"\x00\x00")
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
