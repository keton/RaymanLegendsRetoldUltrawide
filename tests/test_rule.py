#!/usr/bin/env python3
"""Test text .rule files against a dumped decompressed page.

Each rule must match exactly once in the buffer left by the previous rule.
Usage: test_rule.py --page dumps/json/page_62319_<hash> [--rules-dir patches]
"""
import argparse
import glob
import os
import sys
from collections import namedtuple
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

from rule_format import RuleFormatError, parse_rule


class RuleError(ValueError):
    pass


RuleResult = namedtuple("RuleResult", "path hits offset find_len repl_len")


def load_rules(directory: str):
    """Yield (path, find, replace) for every valid rule in `directory`."""
    paths = sorted(glob.glob(os.path.join(directory, "*.rule")))
    if not paths:
        raise RuleError(f"no .rule files in {directory}")
    for path in paths:
        try:
            find, repl = parse_rule(path)
        except RuleFormatError as error:
            raise RuleError(str(error)) from error
        yield path, find, repl


def apply_rules(page: bytes, rules):
    """Apply rules sequentially to the current buffer.

    This mirrors the DLL: each rule searches the buffer left by the previous
    rule. Returns the patched bytes and one RuleResult per rule.
    """
    patched = bytearray(page)
    results = []
    for path, find, repl in rules:
        hits = patched.count(find)
        offset = patched.find(find)
        results.append(RuleResult(path, hits, offset, len(find), len(repl)))
        if hits:
            patched = patched.replace(find, repl)
    return bytes(patched), results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", required=True)
    ap.add_argument("--rules-dir", default="patches")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args()

    try:
        page = open(args.page, "rb").read()
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    try:
        rules = list(load_rules(args.rules_dir))
    except RuleError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    patched, results = apply_rules(page, rules)
    failures = 0
    for result in results:
        print(f"rule: {result.path}")
        print(
            f"  page={len(page)} hits={result.hits} offset={result.offset} "
            f"lengths={result.find_len}/{result.repl_len}"
        )
        if result.hits == 1:
            print("  MATCH")
        elif result.hits == 0:
            print("  NO MATCH")
            failures += 1
        else:
            print("  MULTIPLE MATCHES")
            failures += 1

    if failures:
        print(f"FAILED: {failures} rule(s) did not match exactly once", file=sys.stderr)
        return 1
    if args.apply:
        out = args.out or (os.path.basename(args.page) + ".patched")
        with open(out, "wb") as patched_file:
            patched_file.write(patched)
        print("applied to", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
