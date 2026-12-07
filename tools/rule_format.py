"""Parse text .rule files shared by the build baker and the page tester."""

import base64

PAGE_SIZE = 65536


class RuleFormatError(ValueError):
    pass


def parse_rule(path) -> tuple:
    """Return (find, replace, page_len, page_off) for one .rule file.

    page_len is 0 when the rule has no page= gate (debug only), and page_off is
    the expected offset of find inside that decompressed page.
    """
    try:
        text = open(path, encoding="utf-8").read()
    except OSError as error:
        raise RuleFormatError(f"{path}: {error}") from error

    find = repl = None
    page_len = page_off = 0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            if line.startswith("find="):
                find = base64.b64decode(line[5:], validate=True)
            elif line.startswith("replace="):
                repl = base64.b64decode(line[8:], validate=True)
            elif line.startswith("page="):
                length, offset = line[5:].split(",", 1)
                page_len, page_off = int(length), int(offset)
        except ValueError as error:
            raise RuleFormatError(f"{path}: bad {line.split('=', 1)[0]}=: {error}") from error

    if find is None or repl is None:
        raise RuleFormatError(f"{path}: missing find= or replace=")
    if not find or len(find) != len(repl):
        raise RuleFormatError(f"{path}: find/replace must have equal nonzero length")
    if page_len or page_off:
        if not 0 < page_len <= PAGE_SIZE:
            raise RuleFormatError(f"{path}: page length must be 1..{PAGE_SIZE}")
        if page_off < 0 or page_off + len(find) > page_len:
            raise RuleFormatError(f"{path}: page= must leave the whole find inside the page")
    return find, repl, page_len, page_off
