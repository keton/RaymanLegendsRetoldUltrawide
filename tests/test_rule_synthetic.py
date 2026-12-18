#!/usr/bin/env python3
"""Synthetic multi-rule test for test_rule.py. No game data required.

Run by build.sh/CI. The fixture is authored here; only the rule application
code and the page-fit predicate are shared with the real tooling.
"""
import base64
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent
TOOLS = TESTS.parent / "tools"
sys.path.insert(0, str(TOOLS))
TEST_RULE = TESTS / "test_rule.py"

GOLDEN_PAGE = b"alpha-0123456789-beta-ABCDEFGHIJ-gamma"
GOLDEN_EXPECTED = b"alpha-abcdefghij-beta-klmnopqrst-gamma"

failures = []


def check(ok, message):
    if not ok:
        failures.append(message)


def write_rule(directory: Path, name: str, find: bytes, repl: bytes, page=None) -> None:
    lines = [
        "# synthetic",
        f"find={base64.b64encode(find).decode('ascii')}",
        f"replace={base64.b64encode(repl).decode('ascii')}",
    ]
    if page is not None:
        lines.append(f"page={page[0]},{page[1]}")
    (directory / f"{name}.rule").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_cli(page: Path, rules: Path, *extra: str):
    return subprocess.run(
        [sys.executable, str(TEST_RULE), "--page", str(page), "--rules-dir", str(rules), *extra],
        capture_output=True,
        text=True,
    )


def check_application() -> None:
    from phoenix import PAGE_SIZE, rule_fits_page
    from test_rule import apply_rules

    check(rule_fits_page(0, 90, 1000), "anchor inside one page must be accepted")
    check(not rule_fits_page(0, 90, PAGE_SIZE - 50), "anchor crossing a page must be rejected")

    patched, results = apply_rules(
        GOLDEN_PAGE,
        [
            ("first", b"0123456789", b"abcdefghij"),
            ("second", b"ABCDEFGHIJ", b"klmnopqrst"),
        ],
    )
    check(patched == GOLDEN_EXPECTED, "independent rules: wrong patched bytes")
    check([result.hits for result in results] == [1, 1], "independent rules: wrong hit counts")
    check([result.offset for result in results] == [6, 22], "independent rules: wrong offsets")

    patched, results = apply_rules(
        b"0123456789",
        [
            ("a", b"01234", b"aaaaa"),
            ("b", b"23456", b"bbbbb"),
        ],
    )
    check(patched == b"aaaaa56789", "overlap a->b: second rule must not apply")
    check([result.hits for result in results] == [1, 0], "overlap a->b: wrong hit counts")
    check(results[1].offset == -1, "overlap a->b: second rule must report no offset")

    patched, results = apply_rules(
        b"0123456789",
        [
            ("b", b"23456", b"bbbbb"),
            ("a", b"01234", b"aaaaa"),
        ],
    )
    check(patched == b"01bbbbb789", "overlap b->a: first rule must win")
    check([result.hits for result in results] == [1, 0], "overlap b->a: wrong hit counts")

    patched, results = apply_rules(b"0123456789", [("miss", b"zzz", b"yyy")])
    check(patched == b"0123456789", "no-match rule changed the page")
    check(results[0].hits == 0 and results[0].offset == -1, "no-match rule: wrong result")

    gated_page = b"XXXXX0123456789"
    patched, results = apply_rules(
        gated_page, [("g", b"0123456789", b"abcdefghij", len(gated_page), 5)]
    )
    check(patched == b"XXXXXabcdefghij", "gate pass: wrong patched bytes")
    check(results[0].hits == 1 and results[0].offset == 5, "gate pass: wrong result")

    patched, results = apply_rules(
        gated_page, [("g", b"0123456789", b"abcdefghij", len(gated_page) - 1, 5)]
    )
    check(patched == gated_page, "gate wrong length: rule must not apply")
    check(results[0].hits == 0 and results[0].offset == -1, "gate wrong length: wrong result")

    patched, results = apply_rules(
        gated_page, [("g", b"0123456789", b"abcdefghij", len(gated_page), 6)]
    )
    check(patched == gated_page, "gate wrong offset: rule must not apply")
    check(results[0].hits == 0, "gate wrong offset: wrong result")


def check_cli() -> None:
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        page = root / "page.bin"
        page.write_bytes(b"0123456789")
        rules = root / "rules"
        rules.mkdir()
        out = root / "out.bin"

        write_rule(rules, "one", b"01234", b"aaaaa")
        result = run_cli(page, rules, "--apply", "--out", str(out))
        check(result.returncode == 0, f"cli single: rc={result.returncode}\n{result.stderr}")
        check(out.exists() and out.read_bytes() == b"aaaaa56789", "cli single: wrong output")

        rules = root / "overlap"
        rules.mkdir()
        write_rule(rules, "a", b"01234", b"aaaaa")
        write_rule(rules, "b", b"23456", b"bbbbb")
        out = root / "overlap.bin"
        result = run_cli(page, rules, "--apply", "--out", str(out))
        check(result.returncode == 1, f"cli overlap: expected rc=1, got {result.returncode}")
        check("FAILED" in result.stderr, "cli overlap: missing failure message")
        check(not out.exists(), "cli overlap: output must not be written on failure")

        rules = root / "miss"
        rules.mkdir()
        write_rule(rules, "miss", b"zzz", b"yyy")
        result = run_cli(page, rules)
        check(result.returncode == 1, f"cli no-match: expected rc=1, got {result.returncode}")

        rules = root / "bad"
        rules.mkdir()
        write_rule(rules, "bad", b"abc", b"de")
        result = run_cli(page, rules)
        check(result.returncode == 2, f"cli bad-length: expected rc=2, got {result.returncode}")

        rules = root / "gated"
        rules.mkdir()
        write_rule(rules, "gated", b"01234", b"aaaaa", (10, 0))
        out = root / "gated.bin"
        result = run_cli(page, rules, "--apply", "--out", str(out))
        check(result.returncode == 0, f"cli gated pass: rc={result.returncode}\n{result.stderr}")
        check(out.exists() and out.read_bytes() == b"aaaaa56789", "cli gated pass: wrong output")

        rules = root / "gated_bad"
        rules.mkdir()
        write_rule(rules, "gated", b"01234", b"aaaaa", (10, 1))
        result = run_cli(page, rules)
        check(result.returncode == 1, f"cli gated mismatch: expected rc=1, got {result.returncode}")
        check("GATE MISMATCH" in result.stdout, "cli gated mismatch: missing gate error")

        rules = root / "gated_other"
        rules.mkdir()
        write_rule(rules, "gated", b"01234", b"aaaaa", (11, 0))
        result = run_cli(page, rules)
        check(result.returncode == 0, f"cli other page: expected rc=0, got {result.returncode}")
        check("SKIP" in result.stdout, "cli other page: missing skip message")


def check_golden() -> None:
    from phoenix import PAGE_SIZE

    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        assets = root / "assets"
        assets.mkdir()
        rules = root / "rules"
        rules.mkdir()
        metadata = root / "golden"
        metadata.mkdir()
        page = b"AAAAABBBBB"
        (assets / "a.bin").write_bytes(bytes(PAGE_SIZE) + page)
        write_rule(rules, "swap", b"AAAAA", b"CCCCC")
        meta = {
            "rule": "swap",
            "asset": "a.bin",
            "chunk": 1,
            "page": {"size": len(page), "sha256": hashlib.sha256(page).hexdigest()},
            "hits": 1,
            "offset": 0,
            "patched_sha256": hashlib.sha256(b"CCCCCBBBBB").hexdigest(),
        }
        (metadata / "swap.json").write_text(json.dumps(meta), encoding="utf-8")

        def run_golden(*extra: str):
            return subprocess.run(
                [
                    sys.executable,
                    str(TESTS / "test_rules_golden.py"),
                    "--assets", str(assets),
                    "--rules-dir", str(rules),
                    "--metadata-dir", str(metadata),
                    *extra,
                ],
                capture_output=True,
                text=True,
            )

        result = run_golden()
        check(result.returncode == 0, f"golden assets: rc={result.returncode}\n{result.stderr}")
        check("OK: real-page golden" in result.stdout, "golden assets: missing OK")

        (assets / "a.bin").write_bytes(bytes(PAGE_SIZE) + b"XXXXXBBBBB")
        result = run_golden()
        check(
            result.returncode == 1,
            f"golden changed asset: expected rc=1, got {result.returncode}",
        )
        check(
            "asset changed since metadata" in result.stdout,
            "golden changed asset: missing hash note",
        )
        check("FAIL swap" in result.stdout, "golden changed asset: missing rule failure")

        (assets / "a.bin").write_bytes(bytes(PAGE_SIZE) + page)
        (metadata / "swap.json").unlink()
        result = run_golden()
        check(
            result.returncode == 2,
            f"golden missing metadata: expected rc=2, got {result.returncode}",
        )
        check(
            "without metadata" in result.stderr,
            "golden missing metadata: missing diagnostic",
        )

        # A rule whose 16-byte page gate still matches but whose full find
        # changed must fail even if its metadata claims it matched nothing.
        page = GOLDEN_PAGE
        anchor = GOLDEN_PAGE[6:23]  # b"0123456789-beta-A"
        (assets / "a.bin").write_bytes(bytes(PAGE_SIZE) + page)
        write_rule(rules, "swap", anchor[:-1] + b"X", anchor[:-1] + b"Y", (len(page), 6))
        meta = {
            "rule": "swap",
            "asset": "a.bin",
            "chunk": 1,
            "page": {"size": len(page), "sha256": hashlib.sha256(page).hexdigest()},
            "hits": 0,
            "offset": -1,
            "patched_sha256": hashlib.sha256(page).hexdigest(),
        }
        (metadata / "swap.json").write_text(json.dumps(meta), encoding="utf-8")
        result = run_golden()
        check(
            result.returncode == 1,
            f"golden blessed no-match: expected rc=1, got {result.returncode}",
        )
        check(
            "FAIL swap hits=0 offset=-1: no match" in result.stdout,
            "golden blessed no-match: missing diagnostic",
        )

        # Metadata cannot move the offset of a rule that does match.
        page = b"AAAAABBBBB"
        (assets / "a.bin").write_bytes(bytes(PAGE_SIZE) + page)
        write_rule(rules, "swap", b"AAAAA", b"CCCCC", (len(page), 0))
        meta.update(
            {
                "page": {"size": len(page), "sha256": hashlib.sha256(page).hexdigest()},
                "hits": 1,
                "offset": 4,
                "patched_sha256": hashlib.sha256(b"CCCCCBBBBB").hexdigest(),
            }
        )
        (metadata / "swap.json").write_text(json.dumps(meta), encoding="utf-8")
        result = run_golden()
        check(
            result.returncode == 1,
            f"golden wrong offset: expected rc=1, got {result.returncode}",
        )

        # Stale metadata without a rule must fail loudly, not be ignored.
        (metadata / "stale.json").write_text("{}\n", encoding="utf-8")
        result = run_golden()
        check(
            result.returncode == 2,
            f"golden extra metadata: expected rc=2, got {result.returncode}",
        )
        check(
            "metadata without a rule: stale" in result.stderr,
            "golden extra metadata: missing diagnostic",
        )
        (metadata / "stale.json").unlink()

        # Rules on one page must agree on the page and patched hashes.
        write_rule(rules, "second", b"BBBBB", b"DDDDD", (len(page), 5))
        other = dict(meta)
        other.update(
            {
                "rule": "second",
                "offset": 5,
                "page": {"size": len(page), "sha256": "0" * 64},
                "patched_sha256": hashlib.sha256(b"CCCCCDDDDD").hexdigest(),
            }
        )
        (metadata / "second.json").write_text(json.dumps(other), encoding="utf-8")
        result = run_golden()
        check(
            result.returncode == 2,
            f"golden disagreeing metadata: expected rc=2, got {result.returncode}",
        )
        check(
            "disagree on the page" in result.stderr,
            "golden disagreeing metadata: missing diagnostic",
        )

        result = run_golden("--assets", str(root / "missing"))
        check(
            result.returncode == 2,
            f"golden missing assets: expected rc=2, got {result.returncode}",
        )


def main() -> int:
    check_application()
    check_cli()
    check_golden()
    if failures:
        for message in failures:
            print(f"FAIL: {message}", file=sys.stderr)
        return 1
    print("synthetic rule test ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
