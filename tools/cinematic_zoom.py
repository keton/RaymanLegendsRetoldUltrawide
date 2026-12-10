#!/usr/bin/env python3
"""Generate the ultrawide zoom patch for fullscreen webm cutscenes.

The cutscene sequence plays `steambot/ui/graphs/ui_fullscreen_webmsequenceplayer.muigraph`.
Its root `UI:CustomRectSimple` node has a float3 scale of (1, 1, 0), which fits
the cinematic frame inside a 16:9 canvas. Scaling X/Y by the active cinematic
aspect over 16:9 makes the active frame fill the screen height; the letterbox
moves off screen and the side bars keep the picture's real aspect.

The rule is a same-size patch on the graph's single decompressed page:

    find   = <16 bytes: node id, float3 type, 1.0, 1.0, 0, count>
    replace= same bytes with X/Y set to the zoom factor

Run only with the extracted asset tree present:

    python3 tools/cinematic_zoom.py
    python3 tools/cinematic_zoom.py --active-aspect 2.0
"""
from __future__ import annotations

import argparse
import struct
from pathlib import Path

from bv2 import BV2Error, Layout, Patch, PatchError, Rule

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GRAPH = (
    ROOT / "game_assets" / "steambot" / "ui" / "graphs"
    / "ui_fullscreen_webmsequenceplayer.muigraph"
)
DEFAULT_OUT = ROOT / "patches" / "cinematic_webm_zoom.rule"

# Integer record for the root UI:CustomRectSimple scale constant:
# node id 459, float3, 1.0, 1.0, compact zero.
ANCHOR = bytes.fromhex("2d 07 29 06 03 00 00 80 3f 03 00 00 80 3f 00 0c")
REFERENCE_ASPECT = 16.0 / 9.0


def build_rule(graph: Path, active_aspect: float, name: str) -> Rule:
    if active_aspect <= REFERENCE_ASPECT:
        raise SystemExit(
            f"active aspect {active_aspect:.6f} is not wider than 16:9"
        )
    zoom = active_aspect / REFERENCE_ASPECT
    zoom_bytes = struct.pack("<f", zoom)
    replace = bytearray(ANCHOR)
    replace[5:9] = zoom_bytes
    replace[10:14] = zoom_bytes
    try:
        layout = Layout.parse_file(graph)
        patch = Patch.create(layout, ANCHOR, bytes(replace))
    except (OSError, BV2Error, PatchError) as error:
        raise SystemExit(str(error)) from error
    return Rule(
        name=name,
        find=patch.find,
        replace=patch.replace,
        page_len=layout.page_len,
        offset=patch.offset,
        comments=[
            "fullscreen webm cutscene [UI:CustomRectSimple]",
            f"root scale 1,1,0 -> {zoom:.6f},{zoom:.6f},0",
            f"active cinematic aspect {active_aspect:.6f}; zoom = aspect / (16/9)",
            f"page: len={layout.page_len} off={patch.offset}",
        ],
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--graph", type=Path, default=DEFAULT_GRAPH)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument(
        "--active-aspect",
        type=float,
        default=2.03,
        help="cinematic frame aspect; the observed cutscene frame is about 2.03:1",
    )
    args = ap.parse_args()

    rule = build_rule(args.graph, args.active_aspect, args.out.stem)
    rule.write(args.out)
    print(
        f"wrote {args.out} (page={rule.page_len}, off={rule.offset}, "
        f"zoom={args.active_aspect / REFERENCE_ASPECT:.6f})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
