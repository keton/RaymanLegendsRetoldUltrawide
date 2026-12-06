#!/usr/bin/env python3
"""Local-only check: the zstd hook signature still names one site.

Reads the signature from `src/zstd_hook.cpp`, rebuilds the mapped image of the
game exe the same way the pattern scanner sees it, and requires exactly one
match. Without the exe it skips, so public CI never needs game data.
"""
import argparse
import mmap
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK_SOURCE = ROOT / "src" / "zstd_hook.cpp"
DEFAULT_EXE = ROOT / "game_data" / "RaymanLegendsRetold_steam.exe"
IMAGE_SCN_MEM_EXECUTE = 0x20000000


def read_signature() -> bytes:
    source = HOOK_SOURCE.read_text(encoding="utf-8")
    match = re.search(r"zstd_signature\[\]\s*=\s*((?:\"[^\"]*\"\s*)+);", source)
    if not match:
        raise ValueError("zstd_signature not found in src/zstd_hook.cpp")
    return bytes.fromhex(" ".join(re.findall(r"\"([^\"]*)\"", match.group(1))))


def mapped_image(image: mmap.mmap) -> tuple[bytearray, int]:
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    if image[pe : pe + 4] != b"PE\0\0":
        raise ValueError("not a PE file")
    section_count = struct.unpack_from("<H", image, pe + 6)[0]
    optional_size = struct.unpack_from("<H", image, pe + 20)[0]
    optional = pe + 24
    headers_size = struct.unpack_from("<I", image, optional + 60)[0]
    sections = pe + 24 + optional_size

    end = 0
    section_data = []
    for i in range(section_count):
        header = sections + i * 40
        virtual_size, virtual_address, raw_size, raw_offset = struct.unpack_from(
            "<IIII", image, header + 8
        )
        characteristics = struct.unpack_from("<I", image, header + 36)[0]
        size = raw_size or virtual_size
        if characteristics & IMAGE_SCN_MEM_EXECUTE:
            end = max(end, virtual_address + size)
        section_data.append((virtual_address, raw_offset, raw_size))

    out = bytearray(end)
    out[:headers_size] = image[:headers_size]
    view = memoryview(image)
    target = memoryview(out)
    for virtual_address, raw_offset, raw_size in section_data:
        n = min(raw_size, end - virtual_address)
        if n > 0:
            target[virtual_address : virtual_address + n] = view[
                raw_offset : raw_offset + n
            ]
    return out, end


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=str(DEFAULT_EXE))
    args = ap.parse_args()

    exe = Path(args.exe)
    if not exe.is_file():
        if args.exe != str(DEFAULT_EXE):
            print(f"error: exe not found: {exe}", file=sys.stderr)
            return 2
        print(f"SKIP: no {exe}; bring your own game copy to run this check")
        return 0

    signature = read_signature()
    with exe.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as image:
        mapped, end = mapped_image(image)

    matches = []
    offset = mapped.find(signature)
    while offset >= 0:
        matches.append(offset)
        offset = mapped.find(signature, offset + 1)
    print(f"scanned {end:#x} bytes, signature {len(signature)} bytes, {len(matches)} match(es)")
    for offset in matches:
        print(f"  match rva={offset:#x}")
    if len(matches) != 1:
        print("error: the hook signature must match exactly one site", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
