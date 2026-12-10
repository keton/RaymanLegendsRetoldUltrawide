"""Same-size FFBV2 patches with a reparse invariant check."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List

from .layout import BV2Error, Layout


class PatchError(ValueError):
    pass


@dataclass(frozen=True)
class Patch:
    offset: int
    find: bytes
    replace: bytes

    @classmethod
    def create(cls, layout: Layout, find: bytes, replace: bytes) -> "Patch":
        if not find or len(find) != len(replace):
            raise PatchError("find/replace must have equal nonzero length")
        try:
            offset = layout.find_unique(find)
        except BV2Error as error:
            raise PatchError(str(error)) from error
        return cls(offset, find, replace)

    @property
    def end(self) -> int:
        return self.offset + len(self.find)


def apply_patches(layout: Layout, patches: Iterable[Patch]) -> bytes:
    data = bytearray(layout.data)
    spans: List[tuple[int, int]] = []
    for patch in patches:
        if patch.offset < 0 or patch.end > len(data):
            raise PatchError(f"patch {patch.offset}..{patch.end} leaves the asset")
        if bytes(data[patch.offset:patch.end]) != patch.find:
            raise PatchError(f"find bytes not present at offset {patch.offset}")
        for start, end in spans:
            if patch.offset < end and start < patch.end:
                raise PatchError("patches overlap")
        spans.append((patch.offset, patch.end))
        data[patch.offset:patch.end] = patch.replace
    return bytes(data)


def _overlaps(start: int, end: int, patches: Iterable[Patch]) -> bool:
    return any(start < patch.end and patch.offset < end for patch in patches)


def verify_patch(original: Layout, patched: bytes, patches: Iterable[Patch]) -> Layout:
    """Reparse the patched bytes and require the layout to be unchanged.

    Only records touched by the patch may differ.  Pool boundaries, string
    count/data, descriptor count/data, and all untouched integer records must
    stay identical.
    """
    patches = list(patches)
    result = Layout.parse_bytes(patched, original.path + " (patched)")
    if result.version != original.version:
        raise PatchError("version changed")
    if result.string_count != original.string_count:
        raise PatchError("string count changed")
    if result.value_count != original.value_count:
        raise PatchError("descriptor count changed")
    if result.integer_count != original.integer_count:
        raise PatchError("integer count changed")
    if result.strings != original.strings:
        raise PatchError("string table changed")
    if result.integers_start != original.integers_start:
        raise PatchError("integer pool moved")
    if result.integers_end != original.integers_end:
        raise PatchError("integer pool size changed")
    if result.descriptors_start != original.descriptors_start:
        raise PatchError("descriptor pool moved")
    if result.descriptors_end != original.descriptors_end:
        raise PatchError("descriptor pool size changed")
    if len(result.descriptors) != len(original.descriptors):
        raise PatchError("descriptor count changed")
    for before, after in zip(original.descriptors, result.descriptors):
        if _overlaps(before.start, before.end, patches):
            continue
        if before.value != after.value or before.encoding != after.encoding:
            raise PatchError(f"descriptor {before.index} changed outside the patch")
    for before, after in zip(original.integers, result.integers):
        if _overlaps(before.start, before.end, patches):
            continue
        if (
            before.start != after.start
            or before.end != after.end
            or before.value != after.value
            or before.encoding != after.encoding
        ):
            raise PatchError(f"integer record {before.index} changed outside the patch")
    for patch in patches:
        if patched[patch.offset:patch.end] != patch.replace:
            raise PatchError(f"patch at {patch.offset} did not apply")
    return result


def make_patch(layout: Layout, find: bytes, replace: bytes) -> Patch:
    return Patch.create(layout, find, replace)


def validate_patch(layout: Layout, patch: Patch) -> Layout:
    patched = apply_patches(layout, [patch])
    return verify_patch(layout, patched, [patch])
