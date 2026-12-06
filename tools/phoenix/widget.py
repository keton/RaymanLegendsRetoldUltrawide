"""Widget record model: fixed prefix fields plus class-specific tails."""

from __future__ import annotations

import struct
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .schema import (
    ANCHOR_POINT,
    ASPECT_RATIO,
    BLENDING_MODE,
    FULL_RECORD_CLASSES,
    FULL_RECORD_SHAPES,
    LAYOUT_METRICS,
    MASK_MODE,
    OFF_ANCHOR,
    OFF_ASPECT,
    OFF_CONSIDER_SIZE,
    OFF_HRES,
    OFF_PIVOT,
    OFF_POSITION,
    OFF_ROTATION,
    OFF_SCALE,
    OFF_WRES,
    OFF_XREP,
    OFF_YREP,
    PhoenixError,
    Reader,
    WIDGET_CLASSES,
    Writer,
    crc32_name,
    enum_name,
    enum_value,
)
from .values import (
    class_fields_from_json,
    class_fields_to_json,
    color_type_from_json,
    color_type_to_json,
    component_from_json,
    component_to_json,
    effect_from_json,
    effect_to_json,
    mask_bits,
    property_value_from_json,
    property_value_to_json,
    read_color_type,
    read_component,
    read_effect_instance,
    read_property_value,
    read_ref,
    ref_from_json,
    ref_to_json,
    write_color_type,
    write_component,
    write_effect_instance,
    write_property_value,
    write_ref,
)

# --------------------------------------------------------------------------
# Widget model
# --------------------------------------------------------------------------


@dataclass
class Widget:
    class_name: str
    object_id: str
    record_offset: int
    values_offset: int
    end_offset: int
    bit_count: int
    mask: bytes
    position: List[float]
    pivot: List[float]
    rotation: float
    scale: List[float]
    consider_size: bool
    anchor_point: int
    x_repositioning: int
    y_repositioning: int
    width_resizing: int
    height_resizing: int
    aspect_ratio: int
    color_tint: Dict[str, Any]
    alpha_tint: float
    blending_mode: int
    visible: bool
    masked: bool
    mask_mode: int
    activate_layer: bool
    name: str = ""
    name_flags: int = 1
    # Offsets for prefix-only classes.
    alpha_offset: int = 0
    blend_offset: int = 0
    visible_offset: int = 0
    masked_offset: int = 0
    maskmode_offset: int = 0
    activate_offset: int = 0
    parsed_full: bool = False
    # Full-record fields (Container/Group).
    property_values: List[Dict[str, Any]] = field(default_factory=list)
    components: List[Dict[str, Any]] = field(default_factory=list)
    effects: List[Dict[str, Any]] = field(default_factory=list)
    class_fields: Dict[str, Any] = field(default_factory=dict)
    game_object_ref: Tuple[int, int, Optional[bytes]] = (0, 0, None)
    enum_entry: int = 0
    effects_count: int = 0
    name_crc: int = 0
    z_index: int = 0
    is_static: bool = False
    template_ref: Tuple[int, int, Optional[bytes]] = (0, 0, None)
    widget_type_ref: Tuple[int, int, Optional[bytes]] = (0, 0, None)
    current_gameobject_ref: Tuple[int, int, Optional[bytes]] = (0, 0, None)
    current_enum_value: int = 0
    group_template_ref: Tuple[int, int, Optional[bytes]] = (0, 0, None)

    # -- convenience -----------------------------------------------------

    def set_scale(self, scale: Any) -> "Widget":
        if isinstance(scale, (int, float)):
            self.scale = [float(scale)] * 3
        else:
            values = [float(x) for x in scale]
            if len(values) == 1:
                values *= 3
            if len(values) != 3:
                raise ValueError("scale needs one or three numbers")
            self.scale = values
        return self

    def set_aspect_ratio(self, value: Any) -> "Widget":
        self.aspect_ratio = enum_value(ASPECT_RATIO, value)
        return self

    def set_anchor_point(self, value: Any) -> "Widget":
        self.anchor_point = enum_value(ANCHOR_POINT, value)
        return self

    def set_repositioning(self, x: Any = None, y: Any = None) -> "Widget":
        if x is not None:
            self.x_repositioning = enum_value(LAYOUT_METRICS, x)
        if y is not None:
            self.y_repositioning = enum_value(LAYOUT_METRICS, y)
        return self

    def set_resizing(self, width: Any = None, height: Any = None) -> "Widget":
        if width is not None:
            self.width_resizing = enum_value(LAYOUT_METRICS, width)
        if height is not None:
            self.height_resizing = enum_value(LAYOUT_METRICS, height)
        return self

    def set_alpha_tint(self, value: float) -> "Widget":
        self.alpha_tint = float(value)
        return self

    def set_visible(self, value: bool) -> "Widget":
        self.visible = bool(value)
        return self

    def to_dict(self) -> Dict[str, Any]:
        return {
            "class": self.class_name,
            "object_id": self.object_id,
            "name": self.name,
            "name_flags": self.name_flags,
            "record_offset": self.record_offset,
            "values_offset": self.values_offset,
            "end_offset": self.end_offset,
            "bit_count": self.bit_count,
            "mask": self.mask.hex(),
            "position": self.position,
            "pivot": self.pivot,
            "rotation": self.rotation,
            "scale": self.scale,
            "consider_size": self.consider_size,
            "anchor_point": enum_name(ANCHOR_POINT, self.anchor_point),
            "anchor_point_value": self.anchor_point,
            "x_repositioning": enum_name(LAYOUT_METRICS, self.x_repositioning),
            "x_repositioning_value": self.x_repositioning,
            "y_repositioning": enum_name(LAYOUT_METRICS, self.y_repositioning),
            "y_repositioning_value": self.y_repositioning,
            "width_resizing": enum_name(LAYOUT_METRICS, self.width_resizing),
            "width_resizing_value": self.width_resizing,
            "height_resizing": enum_name(LAYOUT_METRICS, self.height_resizing),
            "height_resizing_value": self.height_resizing,
            "aspect_ratio": enum_name(ASPECT_RATIO, self.aspect_ratio),
            "aspect_ratio_value": self.aspect_ratio,
            "color_tint": color_type_to_json(self.color_tint),
            "alpha_tint": self.alpha_tint,
            "blending_mode": enum_name(BLENDING_MODE, self.blending_mode),
            "blending_mode_value": self.blending_mode,
            "visible": self.visible,
            "masked": self.masked,
            "mask_mode": enum_name(MASK_MODE, self.mask_mode),
            "mask_mode_value": self.mask_mode,
            "activate_layer": self.activate_layer,
            "alpha_offset": self.alpha_offset,
            "blend_offset": self.blend_offset,
            "visible_offset": self.visible_offset,
            "masked_offset": self.masked_offset,
            "maskmode_offset": self.maskmode_offset,
            "activate_offset": self.activate_offset,
            "parsed_full": self.parsed_full,
            "property_values": [property_value_to_json(v) for v in self.property_values],
            "components": [component_to_json(v) for v in self.components],
            "effects": [effect_to_json(v) for v in self.effects],
            "class_fields": class_fields_to_json(self.class_fields),
            "game_object_ref": ref_to_json(self.game_object_ref),
            "enum_entry": self.enum_entry,
            "effects_count": self.effects_count,
            "name_crc": self.name_crc,
            "z_index": self.z_index,
            "is_static": self.is_static,
            "template_ref": ref_to_json(self.template_ref),
            "widget_type_ref": ref_to_json(self.widget_type_ref),
            "current_gameobject_ref": ref_to_json(self.current_gameobject_ref),
            "current_enum_value": self.current_enum_value,
            "group_template_ref": ref_to_json(self.group_template_ref),
        }

    @classmethod
    def from_dict(cls, value: Dict[str, Any]) -> "Widget":
        return cls(
            class_name=value["class"],
            object_id=value["object_id"],
            record_offset=int(value["record_offset"]),
            values_offset=int(value["values_offset"]),
            end_offset=int(value["end_offset"]),
            bit_count=int(value["bit_count"]),
            mask=bytes.fromhex(value["mask"]),
            position=[float(x) for x in value["position"]],
            pivot=[float(x) for x in value["pivot"]],
            rotation=float(value["rotation"]),
            scale=[float(x) for x in value["scale"]],
            consider_size=bool(value["consider_size"]),
            anchor_point=enum_value(ANCHOR_POINT, value.get("anchor_point_value", value.get("anchor_point", 0))),
            x_repositioning=enum_value(LAYOUT_METRICS, value.get("x_repositioning_value", value.get("x_repositioning", 0))),
            y_repositioning=enum_value(LAYOUT_METRICS, value.get("y_repositioning_value", value.get("y_repositioning", 0))),
            width_resizing=enum_value(LAYOUT_METRICS, value.get("width_resizing_value", value.get("width_resizing", 0))),
            height_resizing=enum_value(LAYOUT_METRICS, value.get("height_resizing_value", value.get("height_resizing", 0))),
            aspect_ratio=enum_value(ASPECT_RATIO, value.get("aspect_ratio_value", value.get("aspect_ratio", 0))),
            color_tint=color_type_from_json(value["color_tint"]),
            alpha_tint=float(value["alpha_tint"]),
            blending_mode=enum_value(BLENDING_MODE, value.get("blending_mode_value", value.get("blending_mode", 0))),
            visible=bool(value["visible"]),
            masked=bool(value["masked"]),
            mask_mode=enum_value(MASK_MODE, value.get("mask_mode_value", value.get("mask_mode", 0))),
            activate_layer=bool(value["activate_layer"]),
            name=value.get("name", ""),
            name_flags=int(value.get("name_flags", 1)),
            alpha_offset=int(value.get("alpha_offset", 0)),
            blend_offset=int(value.get("blend_offset", 0)),
            visible_offset=int(value.get("visible_offset", 0)),
            masked_offset=int(value.get("masked_offset", 0)),
            maskmode_offset=int(value.get("maskmode_offset", 0)),
            activate_offset=int(value.get("activate_offset", 0)),
            parsed_full=bool(value.get("parsed_full", False)),
            property_values=[property_value_from_json(v) for v in value.get("property_values", [])],
            components=[component_from_json(v) for v in value.get("components", [])],
            effects=[effect_from_json(v) for v in value.get("effects", [])],
            class_fields=class_fields_from_json(value.get("class_fields", {})),
            game_object_ref=ref_from_json(value.get("game_object_ref", {})),
            enum_entry=int(value.get("enum_entry", 0)),
            effects_count=int(value.get("effects_count", 0)),
            name_crc=int(value.get("name_crc", 0)),
            z_index=int(value.get("z_index", 0)),
            is_static=bool(value.get("is_static", False)),
            template_ref=ref_from_json(value.get("template_ref", {})),
            widget_type_ref=ref_from_json(value.get("widget_type_ref", {})),
            current_gameobject_ref=ref_from_json(value.get("current_gameobject_ref", {})),
            current_enum_value=int(value.get("current_enum_value", 0)),
            group_template_ref=ref_from_json(value.get("group_template_ref", {})),
        )

# --------------------------------------------------------------------------
# Record parsing / encoding
# --------------------------------------------------------------------------


def parse_widget(tail: bytes, record_offset: int) -> Widget:
    r = Reader(tail, record_offset)
    guid_bytes = r.guid()
    object_id = str(uuid.UUID(bytes_le=guid_bytes))
    class_crc = r.u32()
    class_name = next((name for name in WIDGET_CLASSES if crc32_name(name) == class_crc), None)
    if class_name is None:
        raise PhoenixError(f"not a widget record at {record_offset:#x} (class CRC {class_crc:#x})")
    bit_count = r.u8()
    mask_len = (bit_count + 7) // 8
    mask = r.take(mask_len)
    bits = mask_bits(bit_count, mask)
    if not bits or bits[0] != 0:
        raise PhoenixError(f"unexpected widget mask at {record_offset:#x}: {mask.hex()}")
    values_offset = r.pos

    position = r.floats(3)
    pivot = r.floats(3)
    rotation = r.f32()
    scale = r.floats(3)
    consider_size = bool(r.u8())
    anchor = r.u32()
    xrep = r.u32()
    yrep = r.u32()
    wres = r.u32()
    hres = r.u32()
    aspect = r.u32()
    color_tint = read_color_type(r)
    alpha_offset = r.pos
    alpha = r.f32()
    blend_offset = r.pos
    blending = r.u32()
    visible_offset = r.pos
    visible = bool(r.u8())
    masked_offset = r.pos
    masked = bool(r.u8())
    maskmode_offset = r.pos
    maskmode = r.u32()
    activate_offset = r.pos
    activate = bool(r.u8())

    widget = Widget(
        class_name=class_name,
        object_id=object_id,
        record_offset=record_offset,
        values_offset=values_offset,
        end_offset=r.pos,
        bit_count=bit_count,
        mask=mask,
        position=position,
        pivot=pivot,
        rotation=rotation,
        scale=scale,
        consider_size=consider_size,
        anchor_point=anchor,
        x_repositioning=xrep,
        y_repositioning=yrep,
        width_resizing=wres,
        height_resizing=hres,
        aspect_ratio=aspect,
        color_tint=color_tint,
        alpha_tint=alpha,
        blending_mode=blending,
        visible=visible,
        masked=masked,
        mask_mode=maskmode,
        activate_layer=activate,
        alpha_offset=alpha_offset,
        blend_offset=blend_offset,
        visible_offset=visible_offset,
        masked_offset=masked_offset,
        maskmode_offset=maskmode_offset,
        activate_offset=activate_offset,
    )

    if class_name in FULL_RECORD_CLASSES:
        _parse_full_record(r, widget)
    return widget


def _parse_common_tail(r: Reader, widget: Widget) -> None:
    count = r.u8()
    widget.property_values = [read_property_value(r) for _ in range(count)]
    widget.game_object_ref = read_ref(r)
    widget.enum_entry = r.u32()
    count = r.u8()
    widget.effects = [read_effect_instance(r) for _ in range(count)]
    widget.effects_count = len(widget.effects)
    count = r.u8()
    widget.components = [read_component(r) for _ in range(count)]
    widget.name_crc = r.u32()
    widget.name, widget.name_flags = r.string()
    widget.z_index = r.u32()
    widget.is_static = bool(r.u8())


def _read_image_tail(r: Reader) -> Dict[str, Any]:
    image_ref = read_ref(r)
    dynamic_image_id, dynamic_image_id_flags = r.string()
    return {
        "image_ref": image_ref,
        "dynamic_image_id": dynamic_image_id,
        "dynamic_image_id_flags": dynamic_image_id_flags,
        "texture_filtering": r.u32(),
        "texture_addressing_mode": r.u32(),
        "uv_offset": r.floats(2),
        "uv_scale": r.floats(2),
        "uv_rotation": r.f32(),
        "uv_apply_rotation_after_scale": bool(r.u8()),
        "dynamic_image_sizing": r.u32(),
        "fill_mode": r.u32(),
    }


def _read_label_tail(r: Reader) -> Dict[str, Any]:
    text, text_flags = r.string()
    displayed_text, displayed_text_flags = r.string()
    html = bool(r.u8())
    visuals_affect_line_height = bool(r.u8())
    localization_id, localization_id_flags = r.string()
    post_process_text = bool(r.u8())
    loadable_asset_group_ref = read_ref(r)
    allow_resize = bool(r.u8())
    resize_anchor = r.u32()
    text_style_ref = read_ref(r)
    alignment_x = r.u32()
    flip_when_rtl = bool(r.u8())
    alignment_y = r.u32()
    line_spacing = r.f32()
    letter_spacing = r.f32()
    relative_offset_y = r.f32()
    absolute_offset_y = r.f32()
    text_plane = r.floats(2)
    horizontal_overflow = r.u32()
    horizontal_sizing = r.u32()
    vertical_overflow = r.u32()
    vertical_sizing = r.u32()
    max_char_count_per_line = r.f32()
    max_line_count = r.f32()
    displayed_offset = r.floats(3)
    displayed_size = r.floats(2)
    baseline_y = r.f32()
    active_area_type = r.u32()
    return {
        "text": text,
        "text_flags": text_flags,
        "displayed_text": displayed_text,
        "displayed_text_flags": displayed_text_flags,
        "html": html,
        "visuals_affect_line_height": visuals_affect_line_height,
        "localization_id": localization_id,
        "localization_id_flags": localization_id_flags,
        "post_process_text": post_process_text,
        "loadable_asset_group_ref": loadable_asset_group_ref,
        "allow_resize": allow_resize,
        "resize_anchor": resize_anchor,
        "text_style_ref": text_style_ref,
        "alignment_x": alignment_x,
        "flip_when_rtl": flip_when_rtl,
        "alignment_y": alignment_y,
        "line_spacing": line_spacing,
        "letter_spacing": letter_spacing,
        "relative_offset_y": relative_offset_y,
        "absolute_offset_y": absolute_offset_y,
        "text_plane": text_plane,
        "horizontal_overflow": horizontal_overflow,
        "horizontal_sizing": horizontal_sizing,
        "vertical_overflow": vertical_overflow,
        "vertical_sizing": vertical_sizing,
        "max_char_count_per_line": max_char_count_per_line,
        "max_line_count": max_line_count,
        "displayed_offset": displayed_offset,
        "displayed_size": displayed_size,
        "baseline_y": baseline_y,
        "active_area_type": active_area_type,
    }


def _parse_full_record(r: Reader, widget: Widget) -> None:
    expected = FULL_RECORD_SHAPES.get(widget.class_name)
    if expected is None:  # pragma: no cover
        raise PhoenixError(f"no full-record layout for {widget.class_name}")
    expected_count, expected_mask = expected
    if widget.bit_count != expected_count or widget.mask != expected_mask:
        raise PhoenixError(
            f"{widget.class_name} schema changed: count={widget.bit_count} mask={widget.mask.hex()}"
        )

    _parse_common_tail(r, widget)
    if widget.class_name == "ContainerWidgetInstance":
        widget.template_ref = read_ref(r)
        widget.widget_type_ref = read_ref(r)
        widget.current_gameobject_ref = read_ref(r)
        widget.current_enum_value = r.u32()
    elif widget.class_name == "GroupInstance":
        widget.group_template_ref = read_ref(r)
    elif widget.class_name == "ImageWidgetInstance":
        widget.class_fields = _read_image_tail(r)
    elif widget.class_name == "LabelWidgetInstance":
        widget.class_fields = _read_label_tail(r)
    widget.end_offset = r.pos
    widget.parsed_full = True


def _write_common_tail(w: Writer, widget: Widget) -> None:
    w.u8(len(widget.property_values))
    for value in widget.property_values:
        write_property_value(w, value)
    write_ref(w, widget.game_object_ref)
    w.u32(widget.enum_entry).u8(len(widget.effects))
    for effect in widget.effects:
        write_effect_instance(w, effect)
    w.u8(len(widget.components))
    for component in widget.components:
        write_component(w, component)
    w.u32(widget.name_crc)
    w.string(widget.name, widget.name_flags)
    w.u32(widget.z_index).u8(1 if widget.is_static else 0)


def _write_image_tail(w: Writer, widget: Widget) -> None:
    value = widget.class_fields
    write_ref(w, value["image_ref"])
    w.string(value["dynamic_image_id"], value["dynamic_image_id_flags"])
    w.u32(value["texture_filtering"])
    w.u32(value["texture_addressing_mode"])
    w.floats(value["uv_offset"])
    w.floats(value["uv_scale"])
    w.f32(value["uv_rotation"])
    w.u8(1 if value["uv_apply_rotation_after_scale"] else 0)
    w.u32(value["dynamic_image_sizing"])
    w.u32(value["fill_mode"])


def _write_label_tail(w: Writer, widget: Widget) -> None:
    value = widget.class_fields
    w.string(value["text"], value["text_flags"])
    w.string(value["displayed_text"], value["displayed_text_flags"])
    w.u8(1 if value["html"] else 0)
    w.u8(1 if value["visuals_affect_line_height"] else 0)
    w.string(value["localization_id"], value["localization_id_flags"])
    w.u8(1 if value["post_process_text"] else 0)
    write_ref(w, value["loadable_asset_group_ref"])
    w.u8(1 if value["allow_resize"] else 0)
    w.u32(value["resize_anchor"])
    write_ref(w, value["text_style_ref"])
    w.u32(value["alignment_x"])
    w.u8(1 if value["flip_when_rtl"] else 0)
    w.u32(value["alignment_y"])
    for key in (
        "line_spacing",
        "letter_spacing",
        "relative_offset_y",
        "absolute_offset_y",
    ):
        w.f32(value[key])
    w.floats(value["text_plane"])
    for key in (
        "horizontal_overflow",
        "horizontal_sizing",
        "vertical_overflow",
        "vertical_sizing",
    ):
        w.u32(value[key])
    for key in ("max_char_count_per_line", "max_line_count"):
        w.f32(value[key])
    w.floats(value["displayed_offset"])
    w.floats(value["displayed_size"])
    w.f32(value["baseline_y"])
    w.u32(value["active_area_type"])


def encode_widget(widget: Widget) -> bytes:
    w = Writer()
    w.raw(uuid.UUID(widget.object_id).bytes_le)
    w.u32(crc32_name(widget.class_name)).u8(widget.bit_count).raw(widget.mask)
    w.floats(widget.position).floats(widget.pivot).f32(widget.rotation).floats(widget.scale)
    w.u8(1 if widget.consider_size else 0)
    for value in (
        widget.anchor_point,
        widget.x_repositioning,
        widget.y_repositioning,
        widget.width_resizing,
        widget.height_resizing,
        widget.aspect_ratio,
    ):
        w.u32(value)
    write_color_type(w, widget.color_tint)
    w.f32(widget.alpha_tint).u32(widget.blending_mode)
    w.u8(1 if widget.visible else 0).u8(1 if widget.masked else 0)
    w.u32(widget.mask_mode).u8(1 if widget.activate_layer else 0)

    _write_common_tail(w, widget)
    if widget.class_name == "ContainerWidgetInstance":
        write_ref(w, widget.template_ref)
        write_ref(w, widget.widget_type_ref)
        write_ref(w, widget.current_gameobject_ref)
        w.u32(widget.current_enum_value)
    elif widget.class_name == "GroupInstance":
        write_ref(w, widget.group_template_ref)
    elif widget.class_name == "ImageWidgetInstance":
        _write_image_tail(w, widget)
    elif widget.class_name == "LabelWidgetInstance":
        _write_label_tail(w, widget)
    else:  # pragma: no cover
        raise PhoenixError(f"no full-record encoder for {widget.class_name}")
    return w.bytes()


def patch_widget_prefix(tail: bytearray, widget: Widget) -> None:
    """Rewrite only the fixed widget prefix fields (same size)."""
    struct.pack_into("<3f", tail, widget.values_offset + OFF_POSITION, *widget.position)
    struct.pack_into("<3f", tail, widget.values_offset + OFF_PIVOT, *widget.pivot)
    struct.pack_into("<f", tail, widget.values_offset + OFF_ROTATION, widget.rotation)
    struct.pack_into("<3f", tail, widget.values_offset + OFF_SCALE, *widget.scale)
    tail[widget.values_offset + OFF_CONSIDER_SIZE] = 1 if widget.consider_size else 0
    for offset, value in (
        (OFF_ANCHOR, widget.anchor_point),
        (OFF_XREP, widget.x_repositioning),
        (OFF_YREP, widget.y_repositioning),
        (OFF_WRES, widget.width_resizing),
        (OFF_HRES, widget.height_resizing),
        (OFF_ASPECT, widget.aspect_ratio),
    ):
        struct.pack_into("<I", tail, widget.values_offset + offset, value)
    struct.pack_into("<f", tail, widget.alpha_offset, widget.alpha_tint)
    struct.pack_into("<I", tail, widget.blend_offset, widget.blending_mode)
    tail[widget.visible_offset] = 1 if widget.visible else 0
    tail[widget.masked_offset] = 1 if widget.masked else 0
    struct.pack_into("<I", tail, widget.maskmode_offset, widget.mask_mode)
    tail[widget.activate_offset] = 1 if widget.activate_layer else 0


