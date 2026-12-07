#!/usr/bin/env python3
"""Test text .rule files against a dumped decompressed page.

Each rule must match exactly once in the buffer left by the previous rule, and
a rule's page= gate must agree with the dump. Rules gated to a different page
length are skipped; a same-length gate mismatch still fails.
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

GATE_BYTES = 16


class RuleError(ValueError):
    pass


RuleResult = namedtuple(
    "RuleResult", "path hits offset find_len repl_len page_len page_off"
)


def load_rules(directory: str):
    """Yield (path, find, replace, page_len, page_off) for every valid rule."""
    paths = sorted(glob.glob(os.path.join(directory, "*.rule")))
    if not paths:
        raise RuleError(f"no .rule files in {directory}")
    for path in paths:
        try:
            find, repl, page_len, page_off = parse_rule(path)
        except RuleFormatError as error:
            raise RuleError(str(error)) from error
        yield path, find, repl, page_len, page_off


def gate_error(page: bytes, find: bytes, page_len: int, page_off: int) -> str:
    """Return why a gated rule cannot match `page`, or "" when it passes."""
    if not page_len:
        return ""
    if len(page) != page_len:
        return f"page length {len(page)} != {page_len}"
    prefix = min(GATE_BYTES, len(find))
    if page_off + prefix > len(page):
        return f"page offset {page_off} leaves the page"
    if page[page_off:page_off + prefix] != find[:prefix]:
        return f"find prefix not at page offset {page_off}"
    return ""


def apply_rules(page: bytes, rules):
    """Mirror the DLL: gate each rule, then replace sequentially.

    Rules may be 3-tuples (ungated) or the 5-tuples load_rules returns.
    """
    patched = page
    results = []
    for rule in rules:
        path, find, repl = rule[0], rule[1], rule[2]
        page_len = rule[3] if len(rule) > 3 else 0
        page_off = rule[4] if len(rule) > 4 else 0
        if gate_error(patched, find, page_len, page_off):
            results.append(
                RuleResult(path, 0, -1, len(find), len(repl), page_len, page_off)
            )
            continue
        hits = patched.count(find)
        offset = patched.find(find)
        results.append(
            RuleResult(path, hits, offset, len(find), len(repl), page_len, page_off)
        )
        if hits:
            patched = patched.replace(find, repl)
    return patched, results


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

    gate_errors = {}
    other_pages = set()
    for path, find, _repl, page_len, page_off in rules:
        error = gate_error(page, find, page_len, page_off)
        if not error:
            continue
        # A different page length means the rule targets another page; the DLL
        # skips it. A same-length mismatch is a stale gate and must fail.
        if page_len and len(page) != page_len:
            other_pages.add(path)
        else:
            gate_errors[path] = error

    patched, results = apply_rules(page, rules)
    failures = 0
    for result in results:
        print(f"rule: {result.path}")
        print(
            f"  page={len(page)} hits={result.hits} offset={result.offset} "
            f"lengths={result.find_len}/{result.repl_len}"
        )
        if result.page_len:
            print(f"  gate={result.page_len},{result.page_off}")
        if result.path in other_pages:
            print("  SKIP: rule targets a different page")
            continue
        if result.path in gate_errors:
            print(f"  GATE MISMATCH: {gate_errors[result.path]}")
            failures += 1
        elif result.hits == 1:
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
