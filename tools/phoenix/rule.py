"""Generate same-length .rule snippets for widget prefix edits."""

from __future__ import annotations

import base64
from typing import Any, Dict

from .asset import Asset
from .schema import OFF_ASPECT, PAGE_SIZE, PhoenixError, rule_fits_page
from .widget import Widget

# --------------------------------------------------------------------------
# asset patch rule generation
# --------------------------------------------------------------------------


def make_rule(asset: Asset, widget: Widget, changes: Dict[str, Any]) -> str:
    """Build a same-length .rule snippet for prefix fields up to AspectRatio."""
    if not changes:
        raise ValueError("no changes requested")
    anchor_end = widget.values_offset + OFF_ASPECT + 4
    base = 20 + len(asset.json_bytes)
    if not rule_fits_page(widget.record_offset, anchor_end, base):
        raise PhoenixError(
            f"{widget.name or widget.object_id}: rule anchor crosses a "
            f"{PAGE_SIZE}-byte page boundary"
        )
    page_index = (base + widget.record_offset) // PAGE_SIZE
    page_offset = (base + widget.record_offset) % PAGE_SIZE
    page_len = min(PAGE_SIZE, base + len(asset.tail) - page_index * PAGE_SIZE)
    find = bytearray(asset.tail[widget.record_offset : anchor_end])
    before = widget.to_dict()
    asset.patch(widget.name or widget.object_id, **changes)
    encoded = asset.encode()
    replace = encoded[base + widget.record_offset : base + anchor_end]
    widget.__dict__.update(Widget.from_dict(before).__dict__)

    if len(find) != len(replace):
        raise PhoenixError("rule anchor length changed")
    if find == replace:
        raise PhoenixError("edit did not change the rule anchor")
    occurrences = asset.tail.count(bytes(find))
    if occurrences != 1:
        raise PhoenixError(f"anchor is not unique ({occurrences} occurrences)")

    label = widget.name or widget.object_id
    lines = [f"# {label} [{widget.class_name}]"]
    for key, value in changes.items():
        lines.append(f"# {key}: {before.get(key)} -> {value}")
    lines.append(f"# page: len={page_len} off={page_offset}")
    lines.append(f"find={base64.b64encode(bytes(find)).decode('ascii')}")
    lines.append(f"replace={base64.b64encode(replace).decode('ascii')}")
    lines.append(f"page={page_len},{page_offset}")
    return "\n".join(lines) + "\n"


