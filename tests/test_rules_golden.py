#!/usr/bin/env python3
"""Local-only golden check for a real decompressed page.

The page comes from --page/RAYMAN_DUMP_PAGE, or is derived from an extracted
asset tree: the manifest names an asset and a 0-based 64 KiB chunk. Without
either input the test skips, so public CI never needs game data. The committed
manifest holds only hashes, hit counts and offsets; it contains no page bytes.
"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))
DEFAULT_MANIFEST = TESTS / "data" / "onboarding_page_golden.json"
DEFAULT_RULES = ROOT / "patches"
DEFAULT_ASSETS = ROOT / "game_assets"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", default=os.environ.get("RAYMAN_DUMP_PAGE"))
    ap.add_argument("--assets", help="extracted asset tree root (default: ./game_assets)")
    ap.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    ap.add_argument("--rules-dir", default=str(DEFAULT_RULES))
    args = ap.parse_args()

    assets = Path(args.assets) if args.assets else DEFAULT_ASSETS
    if not args.page and not assets.is_dir():
        if args.assets:
            print(f"error: assets root not found: {assets}", file=sys.stderr)
            return 2
        print(
            "SKIP: no --page/RAYMAN_DUMP_PAGE and no ./game_assets; "
            "point --assets at an extracted tree"
        )
        return 0

    try:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"error: manifest: {error}", file=sys.stderr)
        return 2

    from phoenix import PAGE_SIZE
    from test_rule import RuleError, apply_rules, load_rules

    if args.page:
        page_path = Path(args.page)
        if not page_path.is_file():
            print(f"error: page not found: {page_path}", file=sys.stderr)
            return 2
        page = page_path.read_bytes()
        page_source = str(page_path)
    else:
        asset_rel = manifest.get("asset")
        chunk = manifest.get("chunk")
        if asset_rel is None or chunk is None:
            print(
                "error: manifest has no asset/chunk; add them or pass --page",
                file=sys.stderr,
            )
            return 2
        asset_path = assets / asset_rel
        if not asset_path.is_file():
            print(f"error: asset not found: {asset_path}", file=sys.stderr)
            return 2
        start = int(chunk) * PAGE_SIZE
        data = asset_path.read_bytes()
        page = data[start : start + PAGE_SIZE]
        page_source = f"{asset_path} (chunk {chunk})"

    print(f"page: {page_source}")
    page_hash = hashlib.sha256(page).hexdigest()
    expected_page = manifest["page"]
    if len(page) != expected_page["size"] or page_hash != expected_page["sha256"]:
        print(
            f"unsupported page: size={len(page)} sha256={page_hash}\n"
            f"expected:        size={expected_page['size']} sha256={expected_page['sha256']}",
            file=sys.stderr,
        )
        return 1

    try:
        patched, results = apply_rules(page, list(load_rules(args.rules_dir)))
    except RuleError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    expected_rules = {rule["name"]: rule for rule in manifest["rules"]}
    failures = 0
    for result in results:
        name = Path(result.path).stem
        print(
            f"{name}: hits={result.hits} offset={result.offset} "
            f"lengths={result.find_len}/{result.repl_len}"
        )
        expected = expected_rules.pop(name, None)
        if expected is None:
            print(f"  unexpected rule: {name}", file=sys.stderr)
            failures += 1
            continue
        if result.hits != expected["hits"] or result.offset != expected["offset"]:
            print(
                f"  expected hits={expected['hits']} offset={expected['offset']}",
                file=sys.stderr,
            )
            failures += 1
    for name in expected_rules:
        print(f"  missing rule: {name}", file=sys.stderr)
        failures += 1

    patched_hash = hashlib.sha256(patched).hexdigest()
    print(f"patched sha256: {patched_hash}")
    if patched_hash != manifest["patched_sha256"]:
        print(f"  expected {manifest['patched_sha256']}", file=sys.stderr)
        failures += 1

    if failures:
        print(f"FAILED: {failures} mismatch(es)", file=sys.stderr)
        return 1
    print("OK: real-page golden")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
