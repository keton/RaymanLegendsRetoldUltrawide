#!/usr/bin/env python3
"""Generate tests/data/golden/<rule>.json from a local extracted asset tree.

Each metadata file names the asset and 0-based 64 KiB chunk that contains the
rule's page= gate, the expected hit/offset, and the hash after every rule for
that page has been applied. Only hashes and offsets are written; no game bytes
are copied.

Run after adding or changing a rule, or after a game update:

    python3 tools/generate_golden_metadata.py --assets ./game_assets
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

from rule_format import parse_rule
from test_rule import gate_error

PAGE_SIZE = 65536
DEFAULT_ASSETS = ROOT / "game_assets"
DEFAULT_RULES = ROOT / "patches"
DEFAULT_OUT = ROOT / "tests" / "data" / "golden"


def find_rule_page(data: bytes, find: bytes, page_len: int, page_off: int):
    """Return (chunk, offset, page) for the rule's gated page, or None."""
    start = 0
    while True:
        position = data.find(find, start)
        if position < 0:
            return None
        start = position + 1
        chunk = position // PAGE_SIZE
        chunk_start = chunk * PAGE_SIZE
        chunk_len = min(PAGE_SIZE, len(data) - chunk_start)
        offset = position - chunk_start
        if chunk_len == page_len and offset == page_off:
            page = data[chunk_start : chunk_start + chunk_len]
            if not gate_error(page, find, page_len, page_off):
                return chunk, offset, page


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--assets", default=str(DEFAULT_ASSETS))
    ap.add_argument("--rules-dir", default=str(DEFAULT_RULES))
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args()

    assets = Path(args.assets)
    if not assets.is_dir():
        print(f"error: assets root not found: {assets}", file=sys.stderr)
        return 2
    rules_dir = Path(args.rules_dir)
    rule_paths = sorted(rules_dir.glob("*.rule"))
    if not rule_paths:
        print(f"error: no .rule files in {rules_dir}", file=sys.stderr)
        return 2

    asset_paths = sorted(assets.rglob("*.pnxgamedata")) + sorted(assets.rglob("*.muigraph"))
    if not asset_paths:
        print(f"error: no .pnxgamedata or .muigraph under {assets}", file=sys.stderr)
        return 2

    rules = {}
    for path in rule_paths:
        find, replace, page_len, page_off = parse_rule(path)
        rules[path.stem] = (find, replace, page_len, page_off)

    matches = {}
    for name, (find, _replace, page_len, page_off) in rules.items():
        candidates = []
        for asset_path in asset_paths:
            size = asset_path.stat().st_size
            last_chunk = size % PAGE_SIZE or PAGE_SIZE
            if page_len < PAGE_SIZE and last_chunk != page_len:
                continue
            data = asset_path.read_bytes()
            found = find_rule_page(data, find, page_len, page_off)
            if found is not None:
                candidates.append((asset_path, found[0]))
        candidates = sorted(set(candidates))
        if len(candidates) != 1:
            print(
                f"error: rule {name} matched {len(candidates)} asset pages: "
                + ", ".join(f"{path}:{chunk}" for path, chunk in candidates),
                file=sys.stderr,
            )
            return 2
        matches[name] = candidates[0]

    groups = {}
    for name, candidate in matches.items():
        groups.setdefault(candidate, []).append(name)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for (asset_path, chunk), names in sorted(groups.items()):
        data = asset_path.read_bytes()
        start = chunk * PAGE_SIZE
        page = data[start : start + PAGE_SIZE]
        page_hash = hashlib.sha256(page).hexdigest()

        patched = page
        observed = {}
        for name in sorted(names):
            find, replace, page_len, page_off = rules[name]
            error = gate_error(page, find, page_len, page_off)
            if error:
                print(f"error: {name}: {error}", file=sys.stderr)
                return 2
            hits = patched.count(find)
            offset = patched.find(find)
            if hits != 1:
                print(f"error: {name}: matched {hits} time(s) on its page", file=sys.stderr)
                return 2
            if offset != page_off:
                print(
                    f"error: {name}: first hit at {offset}, not the gate offset {page_off}",
                    file=sys.stderr,
                )
                return 2
            observed[name] = (hits, offset)
            patched = patched.replace(find, replace)
        patched_hash = hashlib.sha256(patched).hexdigest()

        asset_rel = asset_path.relative_to(assets).as_posix()
        for name in names:
            hits, offset = observed[name]
            metadata = {
                "rule": name,
                "asset": asset_rel,
                "chunk": chunk,
                "page": {"size": len(page), "sha256": page_hash},
                "hits": hits,
                "offset": offset,
                "patched_sha256": patched_hash,
            }
            path = out_dir / f"{name}.json"
            path.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
            written.append(path.name)

    written_stems = {Path(name).stem for name in written}
    removed = 0
    for stale in out_dir.glob("*.json"):
        if stale.stem not in written_stems:
            stale.unlink()
            removed += 1

    print(f"wrote {len(written)} metadata file(s) to {out_dir}")
    if removed:
        print(f"removed {removed} stale metadata file(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
