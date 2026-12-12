"""Decode the FFBV2 value table and patch string-valued properties.

The layout pools are:

* ``strings``: interned names and values;
* ``integers``: one flat token stream;
* ``descriptors``: one type token per value.

A value covers a slice of the token stream.  The token stream is walked in
order: container values carry their own ``(array_count, pair_count)`` header,
fixed-size values use the engine's type-size table.  This is the grammar the
engine loader at ``0x1401c91f0`` implements; the pool docs in
``docs/bv2_tooling.md`` explain the same thing.

Token meaning is contextual: ``token & 3 == 2`` is a string reference (the
low bit 4 distinguishes a value string from a key string), and
``token & 3 == 3`` with ``token >= 12`` references an earlier value.
Everything else is a literal, usually an ``f32`` bit pattern or an integer
depending on the value type.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .layout import BV2Error, Layout
from .patch import Patch, PatchError
from .scalars import encode_low_tag_varint32

# Token counts for value types 1..13.  Type 0 is the container and carries its
# own header; the token itself is the descriptor value (0 or 1).
TYPE_SIZES = (1, 2, 1, 1, 4, 4, 3, 3, 2, 2, 4, 4, 4)
MAX_TYPE_TOKEN = 0x1B


@dataclass(frozen=True)
class Value:
    index: int
    type_token: int
    start: int
    tokens: Tuple[int, ...]

    @property
    def type(self) -> int:
        return self.type_token >> 1

    @property
    def flag(self) -> int:
        return self.type_token & 1

    @property
    def is_container(self) -> bool:
        return self.type_token <= 1

    @property
    def array_count(self) -> int:
        return self.tokens[0] if self.is_container else 0

    @property
    def pair_count(self) -> int:
        return self.tokens[1] if self.is_container else 0

    def array_tokens(self) -> Tuple[int, ...]:
        return self.tokens[2 : 2 + self.array_count] if self.is_container else ()

    def pairs(self) -> Tuple[Tuple[int, int], ...]:
        if not self.is_container:
            return ()
        base = 2 + self.array_count
        keys = self.tokens[base : base + self.pair_count]
        values = self.tokens[base + self.pair_count : base + 2 * self.pair_count]
        return tuple(zip(keys, values))

    def pair_token_indices(self) -> Tuple[Tuple[int, int], ...]:
        """Token-stream positions of value tokens, paired with their key."""
        if not self.is_container:
            return ()
        base = 2 + self.array_count
        keys = self.tokens[base : base + self.pair_count]
        positions = range(base + self.pair_count, base + 2 * self.pair_count)
        return tuple(zip(keys, positions))


def string_index(token: int) -> Optional[int]:
    return token >> 3 if token & 3 == 2 else None


def value_index(token: int) -> Optional[int]:
    if token & 3 == 3 and token >= 12:
        return (token >> 2) - 3
    return None


def string_token(index: int, *, value: bool = True) -> int:
    """Encode a string reference; value strings set bit 2, keys do not."""
    return (index << 3) | (6 if value else 2)


def parse_values(layout: Layout) -> List[Value]:
    """Walk the descriptor/type pool and return every value in file order."""
    tokens = [record.value for record in layout.integers]
    values: List[Value] = []
    cursor = 0
    for index, descriptor in enumerate(layout.descriptors):
        type_token = descriptor.value
        if type_token > MAX_TYPE_TOKEN:
            raise BV2Error(
                f"{layout.path}: value {index}: type token {type_token} is out of range"
            )
        if type_token <= 1:
            if cursor + 2 > len(tokens):
                raise BV2Error(f"{layout.path}: value {index}: truncated container header")
            array_count, pair_count = tokens[cursor], tokens[cursor + 1]
            if array_count < 0 or pair_count < 0:
                raise BV2Error(f"{layout.path}: value {index}: negative container counts")
            size = array_count + 2 * pair_count + 2
        else:
            value_type = type_token >> 1
            if value_type > len(TYPE_SIZES):
                raise BV2Error(
                    f"{layout.path}: value {index}: unknown value type {value_type}"
                )
            size = TYPE_SIZES[value_type - 1]
        if cursor + size > len(tokens):
            raise BV2Error(f"{layout.path}: value {index}: token slice leaves the pool")
        sliced = tuple(tokens[cursor : cursor + size])
        values.append(Value(index, type_token, cursor, sliced))
        cursor += size

    if cursor != len(tokens):
        raise BV2Error(
            f"{layout.path}: value table covers {cursor} tokens, pool has {len(tokens)}"
        )
    _check_tokens(layout, values)
    _check_root(layout)
    return values


def _check_tokens(layout: Layout, values: Sequence[Value]) -> None:
    for value in values:
        if not value.is_container:
            continue
        for offset, token in enumerate(value.tokens[2:], start=2):
            index = string_index(token)
            if index is not None:
                if index >= len(layout.strings):
                    raise BV2Error(
                        f"{layout.path}: value {value.index}: bad string token {index}"
                    )
                continue
            index = value_index(token)
            if index is not None and index >= value.index:
                raise BV2Error(
                    f"{layout.path}: value {value.index}: forward value reference {index}"
                )


def _check_root(layout: Layout) -> None:
    token = layout.root_value_index
    index = string_index(token)
    if index is not None:
        if index >= len(layout.strings):
            raise BV2Error(f"{layout.path}: root token names a missing string")
        return
    index = value_index(token)
    if index is not None:
        if index >= len(layout.descriptors):
            raise BV2Error(f"{layout.path}: root token names a missing value")
        return


def token_text(layout: Layout, token: int) -> Optional[str]:
    index = string_index(token)
    if index is not None and index < len(layout.strings):
        return layout.strings[index]
    return None


def resolve_token(layout: Layout, token: int) -> str:
    text = token_text(layout, token)
    if text is not None:
        return text
    index = value_index(token)
    if index is not None:
        return f"#{index}"
    return str(token)


def scalar_floats(layout: Layout, value: Value) -> Tuple[float, ...]:
    """Decode float2/float3/float4-style values (types 9, 7, 5)."""
    count = {5: 4, 7: 3, 9: 2}.get(value.type)
    if count is None:
        return ()
    return tuple(
        struct.unpack("<f", struct.pack("<I", token & 0xFFFFFFFF))[0]
        for token in value.tokens[:count]
    )


def object_properties(layout: Layout, value: Value) -> Dict[str, int]:
    """Return only string-keyed properties of a container value."""
    result: Dict[str, int] = {}
    for key, item in value.pairs():
        text = token_text(layout, key)
        if text is not None:
            result[text] = item
    return result


def object_array(layout: Layout, value: Value) -> List[str]:
    return [resolve_token(layout, token) for token in value.array_tokens()]


def find_string_constants(
    layout: Layout, strings: Iterable[str], node_type: str = "native:Constant"
) -> List[Tuple[Value, int]]:
    """Find constants whose ``value`` property is one of ``strings``.

    Returns ``(value, token_stream_position)``; the position is the index in
    the flat integer pool of the value token to replace.
    """
    wanted = set(strings)
    found: List[Tuple[Value, int]] = []
    for value in parse_values(layout):
        if not value.is_container:
            continue
        properties = object_properties(layout, value)
        kind = properties.get("type")
        if kind is None or token_text(layout, kind) != node_type:
            continue
        token = properties.get("value")
        text = token_text(layout, token) if token is not None else None
        if text not in wanted:
            continue
        for key, position in value.pair_token_indices():
            if token_text(layout, key) == "value":
                found.append((value, value.start + position))
                break
    return found


@dataclass(frozen=True)
class StringChange:
    value_index: int
    token_index: int
    old: str
    new: str


@dataclass(frozen=True)
class TokenChange:
    token_index: int
    old: int
    new: int


def value_ref_token(index: int) -> int:
    """Encode a reference to an earlier value."""
    return (index + 3) << 2 | 3


def plan_token_patch(
    layout: Layout,
    replacements: Dict[int, int],
    min_size: int = 0,
    raw: Dict[int, bytes] | None = None,
) -> Tuple[Patch, List[TokenChange]]:
    """Build one same-size patch for explicit token-stream positions.

    ``replacements`` maps an index in ``layout.integers`` to the new 32-bit
    token value.  The caller is responsible for the token's meaning; this only
    checks that the encoded sizes match and makes the byte anchor unique.
    ``raw`` overrides the encoding for a token when a non-canonical same-size
    form is required, such as a zero pin encoded in two bytes.
    """
    if not replacements:
        raise PatchError(f"{layout.path}: no token replacements")
    patched = bytearray(layout.data)
    changes: List[TokenChange] = []
    for token_index, new_token in replacements.items():
        record = layout.integers[token_index]
        encoded = (
            raw[token_index]
            if raw and token_index in raw
            else encode_low_tag_varint32(new_token)
        )
        if len(encoded) != len(record.encoding):
            raise PatchError(
                f"{layout.path}: token {token_index} is {len(record.encoding)} bytes, "
                f"replacement needs {len(encoded)}"
            )
        patched[record.start : record.end] = encoded
        changes.append(TokenChange(token_index, record.value, new_token))
    start = min(layout.integers[i].start for i in replacements)
    end = max(layout.integers[i].end for i in replacements)
    for _ in range(65536):
        find = layout.data[start:end]
        if len(find) >= min_size and len(layout.find_all(find)) == 1:
            break
        if start > 0:
            start -= 1
        elif end < len(layout.data):
            end += 1
        else:
            raise PatchError(f"{layout.path}: cannot make a unique anchor")
    else:
        raise PatchError(f"{layout.path}: cannot make a unique anchor")
    return Patch(offset=start, find=find, replace=bytes(patched[start:end])), changes


def plan_string_patch(
    layout: Layout,
    node_type: str,
    key: str,
    old_values: Iterable[str],
    new_value: str,
) -> Tuple[Patch, List[StringChange]]:
    """Build a same-size patch for string-valued properties of ``node_type``.

    ``new_value`` must already exist in the string table: the rule format is
    same-size and cannot grow the pool.  All matches are combined into one
    unique byte anchor, which keeps the emitted rule a single find/replace.
    """
    wanted = set(old_values)
    try:
        new_token = string_token(layout.strings.index(new_value))
    except ValueError as error:
        raise BV2Error(f"{layout.path}: no interned string {new_value!r}") from error

    values = parse_values(layout)
    changes: List[StringChange] = []
    replacements: Dict[int, bytes] = {}
    for value in values:
        if not value.is_container:
            continue
        properties = object_properties(layout, value)
        kind_token = properties.get("type")
        if kind_token is None or token_text(layout, kind_token) != node_type:
            continue
        for key_token, position in value.pair_token_indices():
            if token_text(layout, key_token) != key:
                continue
            token_index = value.start + position
            record = layout.integers[token_index]
            old = token_text(layout, record.value)
            if old not in wanted:
                continue
            encoded = encode_low_tag_varint32(new_token)
            if len(encoded) != len(record.encoding):
                raise PatchError(
                    f"{layout.path}: token {token_index} is {len(record.encoding)} bytes, "
                    f"replacement needs {len(encoded)}"
                )
            replacements[record.start] = encoded
            changes.append(StringChange(value.index, token_index, old, new_value))
    if not changes:
        raise PatchError(
            f"{layout.path}: no {node_type} {key}= in {sorted(wanted)}"
        )

    patched = bytearray(layout.data)
    for offset, encoded in replacements.items():
        patched[offset : offset + len(encoded)] = encoded
    start = min(replacements)
    end = max(offset + len(data) for offset, data in replacements.items())
    for _ in range(4096):
        find = layout.data[start:end]
        if len(layout.find_all(find)) == 1:
            break
        if start > 0:
            start -= 1
        elif end < len(layout.data):
            end += 1
        else:
            raise PatchError(f"{layout.path}: cannot make a unique anchor")
    else:
        raise PatchError(f"{layout.path}: cannot make a unique anchor")
    return Patch(offset=start, find=find, replace=bytes(patched[start:end])), changes
