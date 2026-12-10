"""Emit a same-size FFBV2 patch as a text .rule file."""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

PAGE_SIZE = 65536


@dataclass
class Rule:
    name: str
    find: bytes
    replace: bytes
    page_len: int
    offset: int
    comments: List[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.find or len(self.find) != len(self.replace):
            raise ValueError("find/replace must have equal nonzero length")
        if not 0 < self.page_len <= PAGE_SIZE:
            raise ValueError(f"page length must be 1..{PAGE_SIZE}")
        if self.offset < 0 or self.offset + len(self.find) > self.page_len:
            raise ValueError("find must fit inside the page at the rule offset")

    def write(self, path: Path | str) -> None:
        lines = [f"# {comment}" for comment in self.comments]
        lines.extend(
            [
                f"find={base64.b64encode(self.find).decode()}",
                f"replace={base64.b64encode(self.replace).decode()}",
                f"page={self.page_len},{self.offset}",
            ]
        )
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
