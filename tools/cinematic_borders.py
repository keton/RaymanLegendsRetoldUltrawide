#!/usr/bin/env python3
"""Generate the cinematic-black-bars removal patch.

`steambot/ui/graphs/ui_screen_sequenceutils.muigraph` is the sequence utility
graph that draws the black cinematic borders. Its compound default for the
`Bar Size % (0-1)` input is a native float constant of 0.125 (12.5% total,
6.25% per side). That is exactly the 90 px bar at 1440p.

The rule replaces the 0.125 float with 0.0, keeping the five-byte token the
same size. Sequences that explicitly feed another bar size are unaffected.

Run only with the extracted asset tree present:

    python3 tools/cinematic_borders.py
"""
from __future__ import annotations

import argparse
from pathlib import Path

from bv2 import BV2Error, Layout, Patch, PatchError, Rule

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GRAPH = (
    ROOT / "game_assets" / "steambot" / "ui" / "graphs"
    / "ui_screen_sequenceutils.muigraph"
)
DEFAULT_OUT = ROOT / "patches" / "cinematic_bars_zero.rule"

# native:Constant, 0.125 float token, float
ANCHOR = bytes.fromhex("69 03 03 01 00 00 3e c9 03")
REPLACE = bytes.fromhex("69 03 03 00 00 00 00 c9 03")


def build_rule(graph: Path) -> Rule:
    try:
        layout = Layout.parse_file(graph)
        patch = Patch.create(layout, ANCHOR, REPLACE)
    except (OSError, BV2Error, PatchError) as error:
        raise SystemExit(str(error)) from error
    return Rule(
        name=DEFAULT_OUT.stem,
        find=patch.find,
        replace=patch.replace,
        page_len=layout.page_len,
        offset=patch.offset,
        comments=[
            "sequence utility graph [Bar Size % (0-1)]",
            "compound default 0.125 -> 0.0 (no cinematic black bars)",
            f"page: len={layout.page_len} off={patch.offset}",
        ],
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", type=Path, default=DEFAULT_GRAPH)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    rule = build_rule(args.graph)
    rule.write(args.out)
    print(f"wrote {args.out} (page={rule.page_len}, off={rule.offset})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
