#!/usr/bin/env python3
"""Local-only semantic check for patches/game_fastboot.rule.

The rule must turn the false branch of the boot graph's
``SB_FirstParty_GetFastBootRequested`` selection into the same ``12`` the
fast-boot branch already uses. This test applies the rule to the retail asset,
reloads the graph, and compares the integer constants before and after.

Without ./game_assets this skips, so public CI needs no game data.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TESTS))

from bv2 import Layout, object_properties, parse_values, token_text, value_index  # noqa: E402
from rule_format import parse_rule  # noqa: E402

PAGE_SIZE = 65536
RULE_NAME = "game_fastboot"
DEFAULT_ASSETS = ROOT / "game_assets"
DEFAULT_RULES = ROOT / "patches"
DEFAULT_METADATA = TESTS / "data" / "golden"


def _text(layout, token):
    try:
        return token_text(layout, token)
    except Exception:
        return None


def _graphs(layout, values):
    for value in values:
        if not value.is_container:
            continue
        try:
            props = object_properties(layout, value)
        except Exception:
            continue
        if "nodesById" in props and "connectionsById" in props:
            yield value.index


def _node_map(layout, values, graph):
    props = object_properties(layout, values[graph])
    nodes = value_index(props["nodesById"])
    if nodes is None:
        raise SystemExit("graph has no nodesById value")
    return {key // 4: value_index(token) for key, token in values[nodes].pairs()}


def _type(layout, values, index):
    if index is None:
        return None
    props = object_properties(layout, values[index])
    return _text(layout, props.get("type"))


def _integer_constants(layout, values, nodes):
    result = {}
    for node_id, index in nodes.items():
        if _type(layout, values, index) != "native:Constant":
            continue
        props = object_properties(layout, values[index])
        if _text(layout, props.get("valueType")) != "integer":
            continue
        result[node_id] = props.get("value")
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--assets", default=str(DEFAULT_ASSETS))
    ap.add_argument("--rules-dir", default=str(DEFAULT_RULES))
    ap.add_argument("--metadata-dir", default=str(DEFAULT_METADATA))
    args = ap.parse_args()

    assets = Path(args.assets)
    if not assets.is_dir():
        if args.assets != str(DEFAULT_ASSETS):
            print(f"error: assets root not found: {assets}", file=sys.stderr)
            return 2
        print(f"SKIP: no extracted asset tree at {assets}")
        return 0

    metadata = json.loads(
        (Path(args.metadata_dir) / f"{RULE_NAME}.json").read_text(encoding="utf-8")
    )
    rule = Path(args.rules_dir) / f"{RULE_NAME}.rule"
    find, replace, page_len, page_off = parse_rule(rule)

    asset = assets / metadata["asset"]
    if not asset.is_file():
        asset = assets / "assets" / metadata["asset"]
    data = asset.read_bytes()
    start = int(metadata["chunk"]) * PAGE_SIZE
    page = data[start : start + page_len]
    if hashlib.sha256(page).hexdigest() != metadata["page"]["sha256"]:
        print("FAIL: page hash does not match golden metadata", file=sys.stderr)
        return 1
    if data[start + page_off : start + page_off + len(find)] != find:
        print("FAIL: rule find is not at the golden page offset", file=sys.stderr)
        return 1
    if data.count(find) != 1:
        print("FAIL: rule find is not unique in the asset", file=sys.stderr)
        return 1

    absolute = start + page_off
    patched = data[:absolute] + replace + data[absolute + len(find) :]
    changed = [i for i in range(start, start + page_len) if data[i] != patched[i]]
    if changed != [absolute + 2, absolute + 3]:
        print(f"FAIL: rule changed unexpected bytes {changed}", file=sys.stderr)
        return 1

    before_layout = Layout.parse_bytes(page, str(asset))
    after_layout = Layout.parse_bytes(
        patched[start : start + page_len], f"{asset} (patched)"
    )
    before_values = parse_values(before_layout)
    after_values = parse_values(after_layout)

    target = None
    for graph in _graphs(before_layout, before_values):
        nodes = _node_map(before_layout, before_values, graph)
        if any(
            _type(before_layout, before_values, index)
            == "SB_FirstParty_GetFastBootRequested"
            for index in nodes.values()
        ):
            target = graph, nodes
            break
    if target is None:
        print("FAIL: no graph has SB_FirstParty_GetFastBootRequested", file=sys.stderr)
        return 1
    graph, before_nodes = target
    after_nodes = _node_map(after_layout, after_values, graph)

    before = _integer_constants(before_layout, before_values, before_nodes)
    after = _integer_constants(after_layout, after_values, after_nodes)
    differences = {
        node_id: (before[node_id], after[node_id])
        for node_id in before.keys() & after.keys()
        if before[node_id] != after[node_id]
    }
    if len(differences) != 1:
        print(f"FAIL: expected one changed constant, got {differences}", file=sys.stderr)
        return 1
    node_id, (old, new) = next(iter(differences.items()))
    if (old, new) != (0, 12):
        print(f"FAIL: node {node_id} changed {old} -> {new}", file=sys.stderr)
        return 1
    if 0 in after.values() or 12 not in after.values():
        print(f"FAIL: patched constants are {sorted(after.values())}", file=sys.stderr)
        return 1

    types = {_type(after_layout, after_values, index) for index in after_nodes.values()}
    if "internal:TypeSelectByLabel" not in types:
        print("FAIL: the fast-boot selection node disappeared", file=sys.stderr)
        return 1

    if hashlib.sha256(patched[start : start + page_len]).hexdigest() != metadata[
        "patched_sha256"
    ]:
        print("FAIL: patched page hash does not match golden metadata", file=sys.stderr)
        return 1

    print(f"OK: {RULE_NAME}: BootFlowIndex false branch 0 -> 12")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
