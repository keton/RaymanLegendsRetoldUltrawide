#!/usr/bin/env python3
"""Test text .rule files against a dumped decompressed page.

Usage: test_rule.py --page dumps/json/page_62319_<hash> [--rules-dir patches/rules]
"""
import argparse
import base64
import glob
import os


def load_rules(directory: str):
    for path in sorted(glob.glob(os.path.join(directory, "*.rule"))):
        find = repl = None
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("find="):
                find = base64.b64decode(line[5:], validate=True)
            elif line.startswith("replace="):
                repl = base64.b64decode(line[8:], validate=True)
        if find is None or repl is None:
            print(f"bad rule: {path}")
            continue
        yield path, find, repl


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--page", required=True)
    ap.add_argument("--rules-dir", default="patches/rules")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--out")
    args = ap.parse_args()

    page = open(args.page, "rb").read()
    patched = bytearray(page)
    for path, find, repl in load_rules(args.rules_dir):
        hits = page.count(find)
        print(f"rule: {path}")
        print(f"  page={len(page)} hits={hits} lengths={len(find)}/{len(repl)}")
        if hits and len(find) == len(repl):
            print("  MATCH")
            patched = patched.replace(find, repl)
        else:
            print("  NO MATCH")
    if args.apply:
        out = args.out or (os.path.basename(args.page) + ".patched")
        open(out, "wb").write(patched)
        print("applied to", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
