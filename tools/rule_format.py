"""Parse text .rule files shared by the build baker and the page tester."""

import base64


class RuleFormatError(ValueError):
    pass


def parse_rule(path) -> tuple:
    """Return the (find, replace) bytes of one .rule file."""
    find = repl = None
    try:
        with open(path, encoding="utf-8") as rule_file:
            for line in rule_file:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("find="):
                    find = base64.b64decode(line[5:], validate=True)
                elif line.startswith("replace="):
                    repl = base64.b64decode(line[8:], validate=True)
    except (OSError, ValueError) as error:
        raise RuleFormatError(f"{path}: {error}") from error
    if find is None or repl is None:
        raise RuleFormatError(f"{path}: missing find= or replace=")
    if not find or len(find) != len(repl):
        raise RuleFormatError(f"{path}: find/replace must have equal nonzero length")
    return find, repl
