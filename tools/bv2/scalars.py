"""Compact scalar codecs used by Snowdrop FFBV2 pools.

The pools are a stream of low-tag varints.  A string reference is encoded as
``(string_index << 3) | 2`` and a literal float constant is a tag-3 record
whose four-byte payload is the IEEE-754 value.  Keep both forms available;
the record context decides which one a value means.
"""
from __future__ import annotations

import struct
from typing import Tuple


class ScalarError(ValueError):
    pass


def _require(data: bytes, offset: int, size: int) -> bytes:
    if offset < 0 or offset + size > len(data):
        raise ScalarError(
            f"need {size} bytes at offset {offset}, buffer is {len(data)} bytes"
        )
    return data[offset:offset + size]


def _sign_extend(value: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return (value ^ sign) - sign


def decode_varuint32(data: bytes, offset: int = 0) -> Tuple[int, int]:
    """Decode the low-two-bit tagged unsigned integer."""
    first = _require(data, offset, 1)[0]
    tag = first & 0x03
    if tag == 0:
        return first >> 2, offset + 1
    if tag == 1:
        packed = int.from_bytes(_require(data, offset, 2), "little")
        return packed >> 2, offset + 2
    if tag == 2:
        packed = int.from_bytes(_require(data, offset, 4), "little")
        return packed >> 2, offset + 4
    return struct.unpack("<I", _require(data, offset + 1, 4))[0], offset + 5


def encode_varuint32(value: int) -> bytes:
    if not 0 <= value <= 0xFFFFFFFF:
        raise ScalarError("unsigned value must fit in 32 bits")
    if value <= 0x3F:
        return bytes([value << 2])
    if value <= 0x3FFF:
        return ((value << 2) | 1).to_bytes(2, "little")
    if value <= 0x3FFFFFFF:
        return ((value << 2) | 2).to_bytes(4, "little")
    return b"\x03" + struct.pack("<I", value)


def decode_low_tag_varint32(data: bytes, offset: int = 0) -> Tuple[int, int]:
    """Decode the low-two-bit tagged signed integer used by the record pool."""
    first = _require(data, offset, 1)[0]
    tag = first & 0x03
    if tag == 0:
        return _sign_extend(first >> 2, 6), offset + 1
    if tag == 1:
        packed = int.from_bytes(_require(data, offset, 2), "little")
        return _sign_extend(packed >> 2, 14), offset + 2
    if tag == 2:
        packed = int.from_bytes(_require(data, offset, 4), "little")
        return _sign_extend(packed >> 2, 30), offset + 4
    return struct.unpack("<i", _require(data, offset + 1, 4))[0], offset + 5


def encode_low_tag_varint32(value: int) -> bytes:
    if not -0x80000000 <= value <= 0x7FFFFFFF:
        raise ScalarError("signed value must fit in 32 bits")
    if -0x20 <= value <= 0x1F:
        return bytes([(value & 0x3F) << 2])
    if -0x2000 <= value <= 0x1FFF:
        payload = value & 0x3FFF
        return ((payload << 2) | 1).to_bytes(2, "little")
    if -0x20000000 <= value <= 0x1FFFFFFF:
        payload = value & 0x3FFFFFFF
        return ((payload << 2) | 2).to_bytes(4, "little")
    return b"\x03" + struct.pack("<i", value)


def decode_inline_float_token(token: int) -> float:
    """Decode the compact immediate-float token form (tag 1)."""
    if token & 0x03 != 1:
        raise ScalarError(f"{token} is not an inline-float token")
    payload = token >> 2
    bits = (
        payload + 0x30000000 if payload >= 0 else payload - 0x30000000
    ) & 0xFFFFFFFF
    return struct.unpack("<f", struct.pack("<I", bits))[0]


def encode_inline_float_token(value: float) -> int:
    bits = struct.unpack("<I", struct.pack("<f", value))[0]
    positive = bits - 0x30000000
    if 0 <= positive <= 0x1FFFFFFF:
        return (positive << 2) | 1
    negative = (bits + 0x30000000) & 0xFFFFFFFF
    if negative >= 0x80000000:
        negative -= 0x100000000
    if -0x20000000 <= negative < 0:
        return (negative << 2) | 1
    raise ScalarError(f"{value!r} is not representable as an inline BV2 float")
