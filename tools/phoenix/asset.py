"""SDPX container and root object model, including EnumAsset bodies."""

from __future__ import annotations

import base64
import json
import struct
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .schema import (
    ASSET_TYPE,
    MAGIC_TYPES,
    PhoenixError,
    Reader,
    TypeTableEntry,
    WIDGET_CLASSES,
    Writer,
    crc32_name,
    enum_name,
    parse_type_table,
)
from .values import (
    any_value_from_json,
    any_value_to_json,
    mask_bits,
    read_any_value,
    read_object_header,
    read_ref,
    ref_from_json,
    ref_to_json,
    write_any_value,
    write_ref,
)
from .widget import Widget, encode_widget, parse_widget, patch_widget_prefix

# --------------------------------------------------------------------------
# Asset
# --------------------------------------------------------------------------


@dataclass
class RootObject:
    object_id: str
    class_name: str
    record_offset: int
    values_offset: int
    bit_count: int
    mask: bytes

    def to_dict(self) -> Dict[str, Any]:
        return {
            "object_id": self.object_id,
            "class": self.class_name,
            "record_offset": self.record_offset,
            "values_offset": self.values_offset,
            "bit_count": self.bit_count,
            "mask": self.mask.hex(),
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "RootObject":
        return cls(
            value["object_id"],
            value["class"],
            int(value["record_offset"]),
            int(value["values_offset"]),
            int(value["bit_count"]),
            bytes.fromhex(value["mask"]),
        )


@dataclass
class EnumEntryRecord:
    name: str
    name_flags: int
    unique_id: int
    bit_count: int
    mask: bytes

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "name_flags": self.name_flags,
            "unique_id": self.unique_id,
            "bit_count": self.bit_count,
            "mask": self.mask.hex(),
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "EnumEntryRecord":
        return cls(
            value.get("name", ""),
            int(value.get("name_flags", 1)),
            int(value["unique_id"]),
            int(value["bit_count"]),
            bytes.fromhex(value["mask"]),
        )


@dataclass
class ConversionValueRecord:
    enum_entry_unique_id: int
    value: Optional[Dict[str, Any]]
    bit_count: int
    mask: bytes

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enum_entry_unique_id": self.enum_entry_unique_id,
            "value": any_value_to_json(self.value),
            "bit_count": self.bit_count,
            "mask": self.mask.hex(),
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "ConversionValueRecord":
        return cls(
            int(value["enum_entry_unique_id"]),
            any_value_from_json(value.get("value")),
            int(value["bit_count"]),
            bytes.fromhex(value["mask"]),
        )


@dataclass
class ConversionRuleRecord:
    rule_name: str
    rule_name_flags: int
    rule_id: int
    conversion_value_type: int
    conversion_values: List[ConversionValueRecord]
    target_enum_ref: Tuple[int, int, Optional[bytes]]
    bit_count: int
    mask: bytes

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_name": self.rule_name,
            "rule_name_flags": self.rule_name_flags,
            "rule_id": self.rule_id,
            "conversion_value_type": self.conversion_value_type,
            "conversion_values": [item.to_dict() for item in self.conversion_values],
            "target_enum_ref": ref_to_json(self.target_enum_ref),
            "bit_count": self.bit_count,
            "mask": self.mask.hex(),
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "ConversionRuleRecord":
        return cls(
            value.get("rule_name", ""),
            int(value.get("rule_name_flags", 1)),
            int(value["rule_id"]),
            int(value["conversion_value_type"]),
            [ConversionValueRecord.from_dict(item) for item in value.get("conversion_values", [])],
            ref_from_json(value.get("target_enum_ref", {})),
            int(value["bit_count"]),
            bytes.fromhex(value["mask"]),
        )


@dataclass
class EnumAssetBody:
    name: str
    name_flags: int
    asset_type: int
    entries: List[EnumEntryRecord]
    conversion_rules: List[ConversionRuleRecord]
    end_offset: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "name_flags": self.name_flags,
            "asset_type": self.asset_type,
            "asset_type_name": enum_name(ASSET_TYPE, self.asset_type),
            "entries": [item.to_dict() for item in self.entries],
            "conversion_rules": [item.to_dict() for item in self.conversion_rules],
            "end_offset": self.end_offset,
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "EnumAssetBody":
        return cls(
            value.get("name", ""),
            int(value.get("name_flags", 1)),
            int(value["asset_type"]),
            [EnumEntryRecord.from_dict(item) for item in value.get("entries", [])],
            [ConversionRuleRecord.from_dict(item) for item in value.get("conversion_rules", [])],
            int(value["end_offset"]),
        )


def read_enum_entry(r: Reader) -> EnumEntryRecord:
    class_crc, bit_count, mask = read_object_header(r)
    if class_crc != crc32_name("EnumEntry"):
        raise PhoenixError(f"unexpected EnumEntry class CRC {class_crc:#x}")
    bits = mask_bits(bit_count, mask)
    name = ""
    name_flags = 0
    unique_id = 0
    for index, present in enumerate(bits):
        if not present:
            continue
        if index == 0:
            name, name_flags = r.string()
        elif index == 1:
            unique_id = r.u32()
        else:
            raise PhoenixError(f"unexpected EnumEntry bit {index}")
    return EnumEntryRecord(name, name_flags, unique_id, bit_count, mask)


def read_conversion_value(r: Reader) -> ConversionValueRecord:
    class_crc, bit_count, mask = read_object_header(r)
    if class_crc != crc32_name("ConversionValue"):
        raise PhoenixError(f"unexpected ConversionValue class CRC {class_crc:#x}")
    bits = mask_bits(bit_count, mask)
    unique_id = 0
    value = None
    for index, present in enumerate(bits):
        if not present:
            continue
        if index == 1:
            unique_id = r.u32()
        elif index == 2:
            value = read_any_value(r)
        else:
            raise PhoenixError(f"unexpected ConversionValue bit {index}")
    return ConversionValueRecord(unique_id, value, bit_count, mask)


def read_conversion_rule(r: Reader) -> ConversionRuleRecord:
    class_crc, bit_count, mask = read_object_header(r)
    if class_crc != crc32_name("ConversionRule"):
        raise PhoenixError(f"unexpected ConversionRule class CRC {class_crc:#x}")
    bits = mask_bits(bit_count, mask)
    rule_name = ""
    rule_name_flags = 0
    rule_id = 0
    value_type = 0
    values: List[ConversionValueRecord] = []
    target_enum_ref = (0, 0, None)
    for index, present in enumerate(bits):
        if not present:
            continue
        if index == 0:
            rule_name, rule_name_flags = r.string()
        elif index == 1:
            rule_id = r.u32()
        elif index == 2:
            value_type = r.u32()
        elif index == 3:
            count = r.u8()
            values = [read_conversion_value(r) for _ in range(count)]
        elif index == 4:
            target_enum_ref = read_ref(r)
        else:
            raise PhoenixError(f"unexpected ConversionRule bit {index}")
    return ConversionRuleRecord(
        rule_name,
        rule_name_flags,
        rule_id,
        value_type,
        values,
        target_enum_ref,
        bit_count,
        mask,
    )


def read_enum_asset_body(r: Reader, root: RootObject) -> EnumAssetBody:
    bits = mask_bits(root.bit_count, root.mask)
    name = ""
    name_flags = 0
    asset_type = 0
    entries: List[EnumEntryRecord] = []
    rules: List[ConversionRuleRecord] = []
    for index, present in enumerate(bits):
        if not present:
            continue
        if index == 0:
            name, name_flags = r.string()
        elif index == 1:
            asset_type = r.u32()
        elif index == 2:
            count = r.u8()
            entries = [read_enum_entry(r) for _ in range(count)]
        elif index == 3:
            count = r.u8()
            rules = [read_conversion_rule(r) for _ in range(count)]
        else:
            raise PhoenixError(f"unexpected EnumAsset bit {index}")
    return EnumAssetBody(name, name_flags, asset_type, entries, rules, r.pos)


def write_enum_entry(w: Writer, entry: EnumEntryRecord) -> None:
    w.raw(b"\x02\x00").u32(crc32_name("EnumEntry")).u8(entry.bit_count).raw(entry.mask)
    for index, present in enumerate(mask_bits(entry.bit_count, entry.mask)):
        if not present:
            continue
        if index == 0:
            w.string(entry.name, entry.name_flags)
        elif index == 1:
            w.u32(entry.unique_id)
        else:
            raise PhoenixError(f"unexpected EnumEntry bit {index}")


def write_conversion_value(w: Writer, value: ConversionValueRecord) -> None:
    w.raw(b"\x02\x00").u32(crc32_name("ConversionValue")).u8(value.bit_count).raw(value.mask)
    for index, present in enumerate(mask_bits(value.bit_count, value.mask)):
        if not present:
            continue
        if index == 1:
            w.u32(value.enum_entry_unique_id)
        elif index == 2:
            write_any_value(w, value.value)
        else:
            raise PhoenixError(f"unexpected ConversionValue bit {index}")


def write_conversion_rule(w: Writer, rule: ConversionRuleRecord) -> None:
    w.raw(b"\x02\x00").u32(crc32_name("ConversionRule")).u8(rule.bit_count).raw(rule.mask)
    for index, present in enumerate(mask_bits(rule.bit_count, rule.mask)):
        if not present:
            continue
        if index == 0:
            w.string(rule.rule_name, rule.rule_name_flags)
        elif index == 1:
            w.u32(rule.rule_id)
        elif index == 2:
            w.u32(rule.conversion_value_type)
        elif index == 3:
            w.u8(len(rule.conversion_values))
            for value in rule.conversion_values:
                write_conversion_value(w, value)
        elif index == 4:
            write_ref(w, rule.target_enum_ref)
        else:
            raise PhoenixError(f"unexpected ConversionRule bit {index}")


def write_enum_asset_body(body: EnumAssetBody, root: RootObject) -> bytes:
    w = Writer()
    for index, present in enumerate(mask_bits(root.bit_count, root.mask)):
        if not present:
            continue
        if index == 0:
            w.string(body.name, body.name_flags)
        elif index == 1:
            w.u32(body.asset_type)
        elif index == 2:
            w.u8(len(body.entries))
            for entry in body.entries:
                write_enum_entry(w, entry)
        elif index == 3:
            w.u8(len(body.conversion_rules))
            for rule in body.conversion_rules:
                write_conversion_rule(w, rule)
        else:
            raise PhoenixError(f"unexpected EnumAsset bit {index}")
    return w.bytes()


@dataclass
class Asset:
    path: Optional[Path]
    version: int
    flags: int
    json_bytes: bytes
    source: Dict[str, Any]
    tail: bytes
    widgets: List[Widget] = field(default_factory=list)
    # Widgets inside GroupTemplate records. They live in the same tail but are
    # not part of the root WidgetInstances array; a group instance's aspect or
    # layout still applies to them at runtime.
    group_widgets: List[Widget] = field(default_factory=list)
    magic: bytes = b""
    root_type: str = ""
    type_table: List[TypeTableEntry] = field(default_factory=list)
    root_object: Optional[RootObject] = None
    enum_body: Optional[EnumAssetBody] = None
    root_end_offset: int = 0
    skipped_widgets: List[Tuple[str, str, str]] = field(default_factory=list)
    dirty_group_widgets: set = field(default_factory=set, repr=False)

    @classmethod
    def from_bytes(cls, data: bytes, path: Optional[Path] = None) -> "Asset":
        if data[:4] != b"SDPX":
            raise PhoenixError(f"{path or '<bytes>'}: expected SDPX header, got {data[:4].hex()}")
        version, flags, json_size, tail_size = struct.unpack_from("<IIII", data, 4)
        if 20 + json_size + tail_size != len(data):
            raise PhoenixError(
                f"{path or '<bytes>'}: SDPX sizes do not match data length "
                f"({20 + json_size + tail_size} != {len(data)})"
            )
        json_bytes = data[20 : 20 + json_size]
        tail = data[20 + json_size :]
        source: Dict[str, Any] = {}
        if flags == 1:
            try:
                text = json_bytes.rstrip(b"\r\n\0").decode("utf-8")
                source = json.JSONDecoder().raw_decode(text)[0]
            except (UnicodeDecodeError, json.JSONDecodeError):
                source = {}
        asset = cls(path, version, flags, json_bytes, source, tail)
        asset.magic = tail[:5]
        asset.root_type = MAGIC_TYPES.get(asset.magic, "")
        asset.type_table = parse_type_table(tail)
        asset._find_widgets()
        asset._find_group_widgets()
        asset._find_root_object()
        return asset

    @classmethod
    def load(cls, path: Path) -> "Asset":
        return cls.from_bytes(Path(path).read_bytes(), Path(path))

    def _find_widget_entry(self, entry: Any, target: List[Widget]) -> None:
        widget_obj = entry.get("Object", {})
        class_name = widget_obj.get("Class")
        object_id = widget_obj.get("ObjectID")
        if class_name not in WIDGET_CLASSES or not object_id:
            return
        try:
            guid_bytes = uuid.UUID(object_id).bytes_le
        except ValueError:
            return
        class_bytes = struct.pack("<I", crc32_name(class_name))
        search = 0
        record_offset = None
        while True:
            index = self.tail.find(guid_bytes, search)
            if index < 0:
                break
            if self.tail[index + 16 : index + 20] == class_bytes:
                record_offset = index
                break
            search = index + 1
        if record_offset is None:
            return
        try:
            widget = parse_widget(self.tail, record_offset)
        except PhoenixError as error:
            self.skipped_widgets.append((object_id, class_name, str(error)))
            return
        widget.name = widget.name or widget_obj.get("Name", "")
        target.append(widget)

    def _find_widgets(self) -> None:
        entries = self.source.get("Object", {}).get("WidgetInstances", [])
        if not isinstance(entries, list):
            return
        for entry in entries:
            self._find_widget_entry(entry, self.widgets)

    def _find_group_widgets(self) -> None:
        seen = set()

        def walk(groups: Any) -> None:
            if not isinstance(groups, list):
                return
            for group in groups:
                if not isinstance(group, dict):
                    continue
                obj = group.get("Object", {})
                entries = obj.get("WidgetInstances", [])
                if isinstance(entries, list):
                    for entry in entries:
                        object_id = entry.get("Object", {}).get("ObjectID")
                        if object_id in seen:
                            continue
                        seen.add(object_id)
                        self._find_widget_entry(entry, self.group_widgets)
                walk(obj.get("Groups", []))

        walk(self.source.get("Object", {}).get("Groups", []))

    def _find_root_object(self) -> None:
        obj = self.source.get("Object", {})
        class_name = obj.get("Class")
        object_id = obj.get("ObjectID")
        if not class_name or not object_id:
            return
        try:
            guid_bytes = uuid.UUID(object_id).bytes_le
        except ValueError:
            return
        class_bytes = struct.pack("<I", crc32_name(class_name))
        search = 0
        while True:
            index = self.tail.find(guid_bytes, search)
            if index < 0:
                return
            if self.tail[index + 16 : index + 20] == class_bytes:
                r = Reader(self.tail, index)
                guid = r.guid()
                crc = r.u32()
                bit_count = r.u8()
                mask = r.take((bit_count + 7) // 8)
                self.root_object = RootObject(
                    str(uuid.UUID(bytes_le=guid)),
                    class_name,
                    index,
                    r.pos,
                    bit_count,
                    mask,
                )
                if class_name == "EnumAsset" and self.flags == 1:
                    self.enum_body = read_enum_asset_body(r, self.root_object)
                    self.root_end_offset = self.enum_body.end_offset
                return
            search = index + 1

    # -- editing ---------------------------------------------------------

    def widget(self, name: str) -> Widget:
        for item in self.widgets + self.group_widgets:
            if item.name == name or item.object_id == name:
                return item
        raise KeyError(f"widget {name!r} not found")

    def patch(self, name: str, **changes: Any) -> Widget:
        widget = self.widget(name)
        for key, value in changes.items():
            if key == "scale":
                widget.set_scale(value)
            elif key == "aspect_ratio":
                widget.set_aspect_ratio(value)
            elif key == "anchor_point":
                widget.set_anchor_point(value)
            elif key == "x_repositioning":
                widget.set_repositioning(x=value)
            elif key == "y_repositioning":
                widget.set_repositioning(y=value)
            elif key == "width_resizing":
                widget.set_resizing(width=value)
            elif key == "height_resizing":
                widget.set_resizing(height=value)
            elif key == "alpha_tint":
                widget.set_alpha_tint(value)
            elif key == "visible":
                widget.set_visible(value)
            else:
                raise KeyError(f"unsupported edit {key!r}")
        if any(item is widget for item in self.group_widgets):
            self.dirty_group_widgets.add(widget.record_offset)
        return widget

    # -- encoding --------------------------------------------------------

    def encode(self) -> bytes:
        tail = bytearray(self.tail)
        for widget in self.widgets:
            if widget.parsed_full:
                encoded = encode_widget(widget)
                original = widget.end_offset - widget.record_offset
                if len(encoded) != original:
                    raise PhoenixError(
                        f"{widget.name}: record length changed {original} -> {len(encoded)}; "
                        "same-length edits only"
                    )
                tail[widget.record_offset : widget.end_offset] = encoded
            else:
                patch_widget_prefix(tail, widget)
        # Group widgets share the prefix layout but their class-specific tails
        # are not modeled; rewrite only the prefix of widgets edited in place.
        for widget in self.group_widgets:
            if widget.record_offset in self.dirty_group_widgets:
                patch_widget_prefix(tail, widget)
        if self.enum_body is not None and self.root_object is not None:
            encoded = write_enum_asset_body(self.enum_body, self.root_object)
            start = self.root_object.values_offset
            end = self.root_end_offset
            if end < start:
                raise PhoenixError(f"{self.path}: invalid EnumAsset body range")
            if len(encoded) != end - start:
                raise PhoenixError(
                    f"{self.path}: EnumAsset body length changed "
                    f"{end - start} -> {len(encoded)}; same-length edits only"
                )
            tail[start:end] = encoded
        json_bytes = self.json_bytes
        return (
            b"SDPX"
            + struct.pack("<IIII", self.version, self.flags, len(json_bytes), len(tail))
            + json_bytes
            + bytes(tail)
        )

    def save(self, path: Path) -> None:
        Path(path).write_bytes(self.encode())

    def to_dict(self, include_source: bool = True, include_raw: bool = True) -> Dict[str, Any]:
        model: Dict[str, Any] = {
            "format": "sdpx/phoenix",
            "version": self.version,
            "flags": self.flags,
            "magic": self.magic.decode("ascii", "replace"),
            "root_type": self.root_type,
            "type_table": [entry.to_dict() for entry in self.type_table],
            "root_object": self.root_object.to_dict() if self.root_object else None,
            "enum_body": self.enum_body.to_dict() if self.enum_body else None,
            "root_end_offset": self.root_end_offset,
            "widgets": [widget.to_dict() for widget in self.widgets],
            "group_widgets": [widget.to_dict() for widget in self.group_widgets],
        }
        if include_source:
            model["source"] = self.source
        if include_raw:
            model["json_bytes"] = base64.b64encode(self.json_bytes).decode("ascii")
            model["tail"] = base64.b64encode(self.tail).decode("ascii")
        return model

    @classmethod
    def from_dict(cls, model: Dict[str, Any]) -> "Asset":
        json_bytes = base64.b64decode(model["json_bytes"])
        tail = base64.b64decode(model["tail"])
        source = model.get("source")
        if not source:
            source = {}
            if model.get("flags", 1) == 1:
                try:
                    source = json.JSONDecoder().raw_decode(
                        json_bytes.rstrip(b"\r\n\0").decode("utf-8")
                    )[0]
                except (UnicodeDecodeError, json.JSONDecodeError):
                    source = {}
        asset = cls(
            None,
            int(model["version"]),
            int(model["flags"]),
            json_bytes,
            source,
            tail,
        )
        asset.magic = tail[:5]
        asset.root_type = MAGIC_TYPES.get(asset.magic, "")
        asset.type_table = (
            [TypeTableEntry.from_dict(item) for item in model["type_table"]]
            if "type_table" in model
            else parse_type_table(tail)
        )
        asset.root_object = (
            RootObject.from_dict(model["root_object"]) if model.get("root_object") else None
        )
        asset.enum_body = (
            EnumAssetBody.from_dict(model["enum_body"]) if model.get("enum_body") else None
        )
        asset.root_end_offset = int(
            model.get(
                "root_end_offset",
                asset.enum_body.end_offset if asset.enum_body else 0,
            )
        )
        asset.widgets = [Widget.from_dict(item) for item in model.get("widgets", [])]
        asset.group_widgets = [
            Widget.from_dict(item) for item in model.get("group_widgets", [])
        ]
        return asset

