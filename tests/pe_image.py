"""Read a Windows exe the way Hooking.Patterns scans it, for golden tests."""
import mmap
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXE = ROOT / "game_data" / "RaymanLegendsRetold_steam.exe"
IMAGE_SCN_MEM_EXECUTE = 0x20000000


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


def parse_pattern(text: str) -> tuple[bytes, bytes]:
    data = bytearray()
    mask = bytearray()
    for token in text.split():
        if token == "?":
            data.append(0)
            mask.append(0)
        else:
            data.append(int(token, 16))
            mask.append(0xFF)
    if not data:
        raise ValueError("empty pattern")
    return bytes(data), bytes(mask)


def find_matches(haystack: bytearray, data: bytes, mask: bytes, end: int | None = None):
    limit = len(haystack) if end is None else end
    if b"".join(data[i : i + 1] for i in range(len(mask)) if mask[i]) == data:
        matches = []
        offset = haystack.find(data, 0, limit)
        while offset >= 0:
            matches.append(offset)
            offset = haystack.find(data, offset + 1, limit)
        return matches

    best = (0, 0)
    i = 0
    while i < len(mask):
        if mask[i]:
            j = i
            while j < len(mask) and mask[j]:
                j += 1
            if j - i > best[1] - best[0]:
                best = (i, j)
            i = j
        else:
            i += 1
    if best[1] - best[0] < 4:
        raise ValueError("pattern needs a four-byte exact run for scanning")

    needle = data[best[0] : best[1]]
    matches = []
    pos = haystack.find(needle, 0, limit)
    while pos >= 0:
        start = pos - best[0]
        if start >= 0 and start + len(data) <= limit:
            if all(not mask[k] or data[k] == haystack[start + k] for k in range(len(data))):
                matches.append(start)
        pos = haystack.find(needle, pos + 1, limit)
    return matches
