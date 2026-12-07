#!/usr/bin/env python3
"""Optional check for group-template widgets and their generated rule.

GroupTemplate widgets live outside the root WidgetInstances array, so they are
not in Asset.widgets. This test uses the retail end-level scene (local-only)
to check that Asset.group_widgets finds them, that --widget resolves them, and
that the committed rule is exactly what the tool generates.
"""
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path.insert(0, str(ROOT / "tools"))

ASSET_REL = (
    "steambot",
    "baked",
    "phoenix",
    "assets",
    "49ec6eac-9a8a-4eca-ae0a-7c843c9a2b77.pnxgamedata",
)
ASSET_CANDIDATES = (
    ROOT.joinpath("game_assets", *ASSET_REL),
    ROOT.joinpath("game_assets", "assets", *ASSET_REL),
)
ASSET = next((path for path in ASSET_CANDIDATES if path.is_file()), ASSET_CANDIDATES[0])
RULE = ROOT / "patches" / "level_end_prompts_aspect.rule"
NAMES = ("ScreenPromptListGrp", "ScreenPrompt_Leave", "ScreenPrompt_Retry")
PAGE_SIZE = 65536


def main() -> int:
    if not ASSET.is_file():
        print(f"SKIP: no extracted asset at {ASSET}")
        return 0

    from phoenix import ASPECT_RATIO, Asset, enum_name, make_rule
    from rule_format import parse_rule

    asset = Asset.load(ASSET)
    names = {widget.name for widget in asset.group_widgets}
    missing = [name for name in NAMES if name not in names]
    if missing:
        print(f"FAIL: group widgets not found: {missing}", file=sys.stderr)
        return 1

    widget = asset.widget("ScreenPromptListGrp")
    if enum_name(ASPECT_RATIO, widget.aspect_ratio) != "None":
        print("FAIL: expected the unpatched group to use AspectRatio_None", file=sys.stderr)
        return 1

    generated = make_rule(asset, widget, {"aspect_ratio": "Smallest"})
    committed = RULE.read_text(encoding="utf-8")
    if generated != committed:
        print(
            f"FAIL: {RULE.name} is stale; regenerate it with:\n"
            "  python3 tools/phoenix_graph.py rule "
            f"{ASSET} --widget ScreenPromptListGrp --aspect-ratio Smallest",
            file=sys.stderr,
        )
        return 1

    find, replace, page_len, page_off = parse_rule(RULE)
    data = ASSET.read_bytes()
    tail_start = 20 + len(asset.json_bytes)
    absolute = tail_start + widget.record_offset
    if data[absolute : absolute + len(find)] != find:
        print("FAIL: rule find bytes are not at the widget record", file=sys.stderr)
        return 1
    page_index = absolute // PAGE_SIZE
    page = data[page_index * PAGE_SIZE : min(len(data), (page_index + 1) * PAGE_SIZE)]
    if len(page) != page_len or page[page_off : page_off + 16] != find[:16]:
        print("FAIL: rule page gate does not match the asset chunk", file=sys.stderr)
        return 1

    patched = data[:absolute] + replace + data[absolute + len(replace) :]
    temp = TESTS / ".group_widget_test.pnxgamedata"
    try:
        temp.write_bytes(patched)
        edited = Asset.load(temp)
        aspect = enum_name(ASPECT_RATIO, edited.widget("ScreenPromptListGrp").aspect_ratio)
        if aspect != "Smallest":
            print(f"FAIL: patched group aspect is {aspect}", file=sys.stderr)
            return 1
    finally:
        temp.unlink(missing_ok=True)

    print("group widget test ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
