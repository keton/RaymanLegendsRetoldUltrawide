#!/usr/bin/env python3
"""Local-only check: each hook signature still names exactly one site.

Reads the patterns from the source that uses them, rebuilds the mapped game
image the same way the pattern scanner sees it, and requires one match each.
Without the exe it skips, so public CI never needs game data.
"""
import argparse
import mmap
import re
import sys
from pathlib import Path

from pe_image import DEFAULT_EXE, ROOT, find_matches, mapped_image, parse_pattern

# kind -> (source file, pattern names). The regex reads the literals the C++
# compiler sees, so the test cannot drift from what ships.
CHECKS = {
    "aspect": (
        "src/aspect_ratio_fix.cpp",
        ("projection_pattern", "scale_pattern", "border_pattern", "game_camera_pattern"),
    ),
    "zstd": ("src/zstd_hook.cpp", ("zstd_signature",)),
    "movie": ("src/movie_hook.cpp",
              ("movie_site0", "movie_site1", "movie_site2", "movie_site3")),
}


def read_patterns(source: Path, names) -> dict[str, str]:
    text = source.read_text(encoding="utf-8")
    found = {}
    for name in names:
        match = re.search(rf"{name}\[\]\s*=\s*((?:\"[^\"]*\"\s*)+);", text)
        if not match:
            raise ValueError(f"{name} not found in {source.relative_to(ROOT)}")
        found[name] = " ".join(re.findall(r"\"([^\"]*)\"", match.group(1)))
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("kind", choices=sorted(CHECKS))
    ap.add_argument("--exe", default=str(DEFAULT_EXE))
    args = ap.parse_args()

    exe = Path(args.exe)
    if not exe.is_file():
        if args.exe != str(DEFAULT_EXE):
            print(f"error: exe not found: {exe}", file=sys.stderr)
            return 2
        print(f"SKIP: no {exe}; bring your own game copy to run this check")
        return 0

    source_name, names = CHECKS[args.kind]
    patterns = read_patterns(ROOT / source_name, names)
    with exe.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as image:
        mapped, end = mapped_image(image)

    print(f"scanned {end:#x} bytes")
    failed = False
    for name, text in patterns.items():
        data, mask = parse_pattern(text)
        matches = find_matches(mapped, data, mask, end)
        print(f"{name}: {len(data)} bytes, {len(matches)} match(es)")
        for offset in matches:
            print(f"  match rva={offset:#x}")
        if len(matches) != 1:
            failed = True
    if failed:
        print(f"error: every {args.kind} pattern must match exactly one site", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
