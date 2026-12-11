"""FFBV2 layout and pool parser.

A graph file is a header, an interned string table, a compact integer record
pool, and a descriptor pool.  This parser exposes those pools and token byte
ranges; it does not claim a semantic node/property model.  The connection
tuple format (source id, source pin, target id, target pin) can be decoded
from the integer records when a caller knows the run it wants.

The on-disk grammar follows the local ``snowdrop-bv2`` research tool.  This is
a clean-room implementation for the mod repo's rule tooling.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import struct
from typing import Dict, List, Optional

from .scalars import (
    ScalarError,
    decode_inline_float_token,
    decode_low_tag_varint32,
    decode_varuint32,
)

MAGIC = b"\xffBV2"
PAGE_SIZE = 65536


class BV2Error(ValueError):
    pass


@dataclass(frozen=True)
class Record:
    index: int
    value: int
    start: int
    end: int
    encoding: bytes
    kind: str
    string_index: Optional[int] = None
    string: Optional[str] = None
    raw_f32: Optional[float] = None

    @property
    def inline_float(self) -> Optional[float]:
        if self.kind != "inline_float":
            return None
        return decode_inline_float_token(self.value)


@dataclass
class Layout:
    data: bytes
    path: str
    version: int
    string_count: int
    value_count: int
    header_unknown: int
    integer_count: int
    root_value_index: int
    header_end: int
    string_lengths_end: int
    strings_start: int
    strings_end: int
    integers_start: int
    integers_end: int
    descriptors_start: int
    descriptors_end: int
    strings: List[str]
    integers: List[Record]
    descriptors: List[Record]

    @classmethod
    def parse_file(cls, path: Path | str) -> "Layout":
        path = Path(path)
        return cls.parse_bytes(path.read_bytes(), str(path))

    @classmethod
    def parse_bytes(cls, data: bytes, path_label: str = "<memory>") -> "Layout":
        if data[:4] != MAGIC:
            raise BV2Error(f"{path_label}: expected FFBV2 magic")
        cursor = 4
        try:
            version, cursor = decode_varuint32(data, cursor)
            if version != 4:
                raise BV2Error(
                    f"{path_label}: unsupported BV2 version {version}; expected 4"
                )
            string_count, cursor = decode_varuint32(data, cursor)
            value_count, cursor = decode_varuint32(data, cursor)
            header_unknown, cursor = decode_varuint32(data, cursor)
            integer_count, cursor = decode_varuint32(data, cursor)
            root_value_index, cursor = decode_varuint32(data, cursor)
            header_end = cursor

            length_codes = []
            for _ in range(string_count):
                code, cursor = decode_varuint32(data, cursor)
                length_codes.append(code)
            string_lengths_end = cursor
            strings_start = cursor
            strings: List[str] = []
            for index, code in enumerate(length_codes):
                byte_length = (code >> 1) + 1
                end = cursor + byte_length
                if end > len(data):
                    raise BV2Error(
                        f"{path_label}: string {index} extends beyond end of file"
                    )
                raw = data[cursor:end]
                if not raw or raw[-1] != 0:
                    raise BV2Error(
                        f"{path_label}: string {index} is not NUL terminated"
                    )
                strings.append(raw[:-1].decode("utf-8"))
                cursor = end
            strings_end = cursor

            integers_start = cursor
            integers: List[Record] = []
            for index in range(integer_count):
                record = _decode_record(data, index, cursor, string_count, strings)
                integers.append(record)
                cursor = record.end
            integers_end = cursor

            descriptors_start = cursor
            descriptors: List[Record] = []
            for index in range(value_count):
                value, end = decode_varuint32(data, cursor)
                descriptors.append(
                    Record(index, value, cursor, end, data[cursor:end], "descriptor")
                )
                cursor = end
            descriptors_end = cursor
            if cursor != len(data):
                raise BV2Error(
                    f"{path_label}: {len(data) - cursor} unparsed bytes at offset {cursor}"
                )
        except ScalarError as error:
            raise BV2Error(f"{path_label}: {error}") from error

        return cls(
            data,
            path_label,
            version,
            string_count,
            value_count,
            header_unknown,
            integer_count,
            root_value_index,
            header_end,
            string_lengths_end,
            strings_start,
            strings_end,
            integers_start,
            integers_end,
            descriptors_start,
            descriptors_end,
            strings,
            integers,
            descriptors,
        )

    @property
    def page_len(self) -> int:
        return len(self.data)

    def find_all(self, needle: bytes) -> List[int]:
        offsets = []
        start = 0
        while True:
            offset = self.data.find(needle, start)
            if offset < 0:
                return offsets
            offsets.append(offset)
            start = offset + 1

    def find_unique(self, needle: bytes) -> int:
        offsets = self.find_all(needle)
        if len(offsets) != 1:
            raise BV2Error(f"anchor occurs {len(offsets)} times; expected once")
        return offsets[0]

    def records(self) -> List[Record]:
        return self.integers + self.descriptors

    def record_at(self, offset: int) -> Optional[Record]:
        for record in self.records():
            if record.start == offset:
                return record
        return None

    def summary(self) -> Dict[str, object]:
        return {
            "path": self.path,
            "version": self.version,
            "string_count": self.string_count,
            "value_count": self.value_count,
            "header_unknown": self.header_unknown,
            "integer_count": self.integer_count,
            "root_value_index": self.root_value_index,
            "header_end": self.header_end,
            "string_lengths_end": self.string_lengths_end,
            "strings_start": self.strings_start,
            "strings_end": self.strings_end,
            "integers_start": self.integers_start,
            "integers_end": self.integers_end,
            "descriptors_start": self.descriptors_start,
            "descriptors_end": self.descriptors_end,
            "size": len(self.data),
        }


def _decode_record(
    data: bytes,
    index: int,
    offset: int,
    string_count: int,
    strings: List[str],
) -> Record:
    value, end = decode_low_tag_varint32(data, offset)
    encoding = data[offset:end]
    first_tag = encoding[0] & 0x03
    string_index = None
    string = None
    raw_f32 = None
    if first_tag == 0x03 and len(encoding) == 5:
        kind = "raw"
        raw_f32 = struct.unpack("<f", encoding[1:5])[0]
    elif value & 0x03 == 1:
        kind = "inline_float"
    elif value & 0x07 == 2 and 0 <= (value >> 3) < string_count:
        kind = "string"
        string_index = value >> 3
        string = strings[string_index]
    else:
        kind = "int"
    return Record(
        index,
        value,
        offset,
        end,
        encoding,
        kind,
        string_index,
        string,
        raw_f32,
    )
