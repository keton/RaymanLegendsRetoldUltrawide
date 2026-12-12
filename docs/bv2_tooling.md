# FFBV2 / `.muigraph` tooling

The repo now has a small `bv2` library for Snowdrop `FFBV2` graph assets
(`.muigraph`, `.mcompoundnode`, and the `FFBV2` sequence files). It replaces
the parsing, same-size patch check, and `.rule` emission that the cinematic
scripts used to duplicate.

Source: `tools/bv2/`; CLI: `tools/bv2_tool.py`.

## Library

```python
from bv2 import Layout, Patch, Rule, object_properties, parse_values, plan_string_patch, plan_token_patch

layout = Layout.parse_file("graph.muigraph")
layout.strings                 # interned names
layout.integers                # Record(index, value, start, end, encoding, kind, ...)
layout.descriptors             # value type tokens, one per value
layout.find_unique(anchor)     # offset of one exact byte sequence
patch = Patch.create(layout, find, replace)   # equal-length, unique anchor
patched = apply_patches(layout, [patch])
verify_patch(layout, patched, [patch])         # reparse; pools/untouched records unchanged
Rule(...).write("patches/name.rule")           # base64 find/replace + page gate

values = parse_values(layout)  # Value(index, type_token, start, tokens)
value = values[267]
value.is_container             # type-token 0 or 1
value.array_tokens()           # array part of a container
value.pairs()                  # (key_token, value_token) property pairs
object_properties(layout, value)          # string-keyed properties
plan_string_patch(layout, "native:Constant", "value", [old], new)
                                          # same-size string patch + changes
plan_token_patch(layout, {token_index: new_token}, min_size=16)
                                          # explicit token-stream patch
```

A value table entry starts with a **type token**, not a byte length:
`type = token >> 1`, `flag = token & 1`. Type 0 is a container whose first
two tokens are `array_count, pair_count`, followed by `array_count` array
tokens and `pair_count` key/value pairs. Types 1..13 are fixed-size scalars
(`1,2,1,1,4,4,3,3,2,2,4,4,4` tokens); the engine's size table is at exe RVA
`0x53d2ea8` in the 454,618,616-byte build. `header_unknown` is not used by the
value walk. The root header field is a token, not a value index.

Token meaning is contextual. `token & 3 == 2` is a string reference
(`index = token >> 3`); value strings set bit 2 (`| 6`) while property keys
use `| 2`, but the index is the same. `token & 3 == 3` with `token >= 12`
references an earlier value (`(token >> 2) - 3`). Everything else is a literal
(the raw 32-bit value in the token stream); float2/3/4 values read those
literals as IEEE-754.

`Record.kind` is one of:

- `string` — `(string_index << 3) | 2`; `record.string` is the interned name;
- `raw` — tag-3 record with a four-byte payload; `record.raw_f32` is the
  literal float (the form used by the cutscene scale/bar constants);
- `inline_float` — compact immediate float; `record.inline_float`;
- `int` — a compact signed integer.

The string/float classification is contextual. A plain integer whose low bits
look like a string reference is reported as `string`; use the raw bytes and
the surrounding records when the meaning matters.

Kept for now but not used by the CLI or the tests: `make_patch` and
`validate_patch` (`tools/bv2/patch.py`), `Layout.record_at`, and the
`PAGE_SIZE` constant in `tools/bv2/layout.py`. They stay as library surface;
delete them when nothing has called them after the next format change.

## CLI

```sh
python3 tools/bv2_tool.py inspect <asset>
python3 tools/bv2_tool.py layout  <asset> --records
python3 tools/bv2_tool.py find    <asset> --hex "69 03 03 01 00 00 3e c9 03"
python3 tools/bv2_tool.py find    <asset> --string "Bar Size % (0-1)"
python3 tools/bv2_tool.py patch   <asset> --find <hex> --replace <hex> --out <asset>
python3 tools/bv2_tool.py rule    <asset> --find <hex> --replace <hex> \
    --name cinematic_bars_zero --out patches/cinematic_bars_zero.rule
python3 tools/bv2_tool.py values  <asset> --type native:Constant
python3 tools/bv2_tool.py set-string <asset> --type native:Constant --key value \
    --from "old/path.webm" --to "" --out <asset.patched> --rule patches/name.rule
```

`values` walks the value table and prints containers, properties, and scalars;
`--type` filters by the named node type's `type` property. `set-string` finds
every `node_type.key` property whose string value is in the repeated `--from`
arguments and replaces it with `--to`. The replacement string must already be
interned: the rule format is same-size and cannot grow the pool. All matches
are combined into one unique find/replace span, so one rule file is emitted.
Both commands reparse the result; `set-string` also reads back every changed
token. `plan_token_patch` is the lower-level writer used by recipes that need
to change type tokens, value references, or connection tuples rather than a
string value.

`patch` reparses the result and rejects any change to pool boundaries, string
table, value count, or untouched records.

## Format coverage

Decoded:

- header (`version`, string/value/integer counts, root token);
- interned string table, including the per-string "property key" flag;
- compact integer token pool, fixed-size scalars, and inline floats;
- value type table and container (`array_count`, `pair_count`) grammar;
- semantic objects: node `type`, properties, arrays, and value references;
- the boot graph's `MultiSelectExecute` stage selector, documented in
  [`boot_flow.md`](boot_flow.md);
- exact byte anchors, same-size patches, and `.rule` gates.

The engine's BV2 loader is at `0x1401c91f0` in the 454,618,616-byte build.
The value size table is at RVA `0x53d2ea8`; both are build-specific and are
recorded here so the next build can be checked against them.

Still engine-specific:

- what each connection tuple pin means for a given node type; the tuple is
  `(source id, source pin, target id, target pin)`, but not every pin has a
  readable name in the file;
- non-string container keys are opaque node/property ids and are printed as
  integers. String-keyed properties are fully readable with
  `object_properties`.

The local research tool `~/.local/RaymanLegendsAssetExtract/tools/snowdrop-bv2`
remains the reference for the pool findings. It is outside this repo and is
not vendored; this library is a clean-room implementation for the mod rules.
It does not decode the value table; this repo's decoder was recovered from the
engine loader and checked against all 1,380 extracted `.muigraph` and
`.mcompoundnode` files.

## Rules

The rules are thin recipes over this library:

```sh
python3 tools/cinematic_zoom.py
python3 tools/cinematic_borders.py
python3 tools/generate_golden_metadata.py --assets ./game_assets
python3 tests/test_rules_golden.py --assets ./game_assets
python3 tests/test_boot_fastboot.py --assets ./game_assets
```

Synthetic coverage is in `tests/test_bv2_synthetic.py` and is part of CTest as
`bv2_synthetic`; real-page coverage stays in the local-only golden test.
`tests/test_boot_fastboot.py` is the semantic check for `game_fastboot.rule`
and skips when the extracted asset tree is absent.
