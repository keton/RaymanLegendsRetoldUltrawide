#!/usr/bin/env python3
"""Local-only golden check: every rule against its real game page.

Every ``patches/<name>.rule`` has exactly one matching
``tests/data/golden/<name>.json`` metadata file. The metadata names the
extracted asset, the 0-based 64 KiB chunk, the page hash, the expected hit and
offset, and the hash after all rules for that page have been applied.

Without ./game_assets this skips, so public CI needs no game data. The
metadata holds only hashes and offsets, never page bytes.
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
DEFAULT_ASSETS = ROOT / "game_assets"
DEFAULT_RULES = ROOT / "patches"
DEFAULT_METADATA = TESTS / "data" / "golden"
PAGE_SIZE = 65536


def paint(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() else text


GREEN, RED, WHITE, DIM = "32", "31", "97", "90"


def load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise SystemExit(f"error: {path}: {error}")


def page_for_metadata(metadata: dict, assets: Path):
    asset_rel = metadata["asset"]
    chunk = int(metadata["chunk"])
    asset_path = assets / asset_rel
    if not asset_path.is_file() and (assets / "assets" / asset_rel).is_file():
        asset_path = assets / "assets" / asset_rel
    if not asset_path.is_file():
        return None, None, f"asset not found: {asset_path}"
    data = asset_path.read_bytes()
    start = chunk * PAGE_SIZE
    page = data[start : start + PAGE_SIZE]
    if not page:
        return None, None, f"{asset_path} has no chunk {chunk}"
    return page, f"{asset_path} (chunk {chunk})", None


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

    rules_dir = Path(args.rules_dir)
    metadata_dir = Path(args.metadata_dir)
    rule_paths = sorted(rules_dir.glob("*.rule"))
    metadata_paths = sorted(metadata_dir.glob("*.json"))
    if not rule_paths:
        print(f"error: no .rule files in {rules_dir}", file=sys.stderr)
        return 2

    rules = {path.stem: path for path in rule_paths}
    metadata = {path.stem: load_json(path) for path in metadata_paths}
    missing_metadata = sorted(set(rules) - set(metadata))
    extra_metadata = sorted(set(metadata) - set(rules))
    if missing_metadata or extra_metadata:
        if missing_metadata:
            print(f"error: rules without metadata: {', '.join(missing_metadata)}", file=sys.stderr)
        if extra_metadata:
            print(f"error: metadata without a rule: {', '.join(extra_metadata)}", file=sys.stderr)
        return 2

    from rule_format import parse_rule
    from test_rule import apply_rules

    groups = {}
    for name, meta in metadata.items():
        if meta.get("rule") != name:
            print(
                f"error: {name}.json names rule {meta.get('rule')!r}",
                file=sys.stderr,
            )
            return 2
        key = (str(meta["asset"]), int(meta["chunk"]))
        groups.setdefault(key, []).append(name)

    failures = []
    for (asset_rel, chunk), names in sorted(groups.items()):
        group_meta = [metadata[name] for name in names]
        page_size = {int(meta["page"]["size"]) for meta in group_meta}
        page_hashes = {str(meta["page"]["sha256"]) for meta in group_meta}
        patched_hashes = {str(meta["patched_sha256"]) for meta in group_meta}
        if len(page_size) != 1 or len(page_hashes) != 1 or len(patched_hashes) != 1:
            print(
                f"error: metadata for {asset_rel} chunk {chunk} disagree on the page",
                file=sys.stderr,
            )
            return 2

        page, page_source, error = page_for_metadata(group_meta[0], assets)
        if error:
            print(paint(f"page: {asset_rel} (chunk {chunk}) [{error}]", DIM))
            for name in sorted(names):
                meta = metadata[name]
                failures.append(
                    (
                        name,
                        f"page={meta['page']['size']},{meta['offset']} ({error})",
                    )
                )
            continue
        expected_size = page_size.pop()
        expected_hash = page_hashes.pop()
        expected_patched = patched_hashes.pop()
        actual_hash = hashlib.sha256(page).hexdigest()
        page_changed = len(page) != expected_size or actual_hash != expected_hash
        note = ""
        if page_changed:
            note = (
                f" [asset changed since metadata: size={len(page)} sha256={actual_hash},"
                f" expected size={expected_size} sha256={expected_hash}]"
            )
        print(f"page: {page_source}{paint(note, DIM)}")

        ordered = sorted(names)
        specs = []
        for name in ordered:
            find, replace, page_len, page_off = parse_rule(rules[name])
            specs.append((str(rules[name]), find, replace, page_len, page_off))
        patched, results = apply_rules(page, specs)
        observed = {Path(result.path).stem: result for result in results}
        for name in ordered:
            meta = metadata[name]
            result = observed[name]
            hits, offset = result.hits, result.offset
            # Do not trust the committed metadata for the match itself: a rule
            # whose full find changed must fail even if metadata says hits=0.
            reasons = []
            if hits < 1:
                reasons.append("no match")
            elif result.page_len and offset != result.page_off:
                reasons.append(
                    f"first hit at {offset}, not page offset {result.page_off}"
                )
            if hits != int(meta["hits"]) or offset != int(meta["offset"]):
                reasons.append(f"expected hits={meta['hits']} offset={meta['offset']}")
            status = (
                paint("FAIL", RED) if reasons else paint("PASS", GREEN)
            )
            line = (
                f"  {status} {paint(name, WHITE)} "
                f"{paint(f'hits={hits} offset={offset}', DIM)}"
            )
            if reasons:
                line += paint(": " + "; ".join(reasons), DIM)
            print(line)
            if reasons:
                failures.append(
                    (
                        name,
                        f"page={meta['page']['size']},{meta['offset']} "
                        f"({'; '.join(reasons)})",
                    )
                )

        actual_patched = hashlib.sha256(patched).hexdigest()
        if actual_patched != expected_patched:
            if page_changed:
                print(
                    paint(
                        f"  note: patched sha256 {actual_patched} (page changed)",
                        DIM,
                    )
                )
            else:
                print(
                    f"  {paint('FAIL', RED)} patched sha256="
                    f"{paint(actual_patched, DIM)}, "
                    f"expected {paint(expected_patched, DIM)}"
                )
                failures.append(
                    (f"{asset_rel} chunk {chunk}", "patched sha256 mismatch")
                )

    if failures:
        print(paint("Unmatched rules:", WHITE))
        for name, detail in failures:
            print(f"  {paint(name, WHITE)} {paint(detail, DIM)}")
        print(paint(f"FAILED: {len(failures)} mismatch(es)", RED))
        return 1
    print("OK: real-page golden")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
