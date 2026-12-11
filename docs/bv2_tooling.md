# FFBV2 / `.muigraph` tooling

The repo now has a small `bv2` library for Snowdrop `FFBV2` graph assets
(`.muigraph`, `.mcompoundnode`, and the `FFBV2` sequence files). It replaces
the parsing, same-size patch check, and `.rule` emission that the cinematic
scripts used to duplicate.

Source: `tools/bv2/`; CLI: `tools/bv2_tool.py`.

## Library

```python
from bv2 import Layout, Patch, Rule

layout = Layout.parse_file("graph.muigraph")
layout.strings                 # interned names
layout.integers                # Record(index, value, start, end, encoding, kind, ...)
layout.descriptors             # value descriptors
layout.find_unique(anchor)     # offset of one exact byte sequence
patch = Patch.create(layout, find, replace)   # equal-length, unique anchor
patched = apply_patches(layout, [patch])
verify_patch(layout, patched, [patch])         # reparse; pools/untouched records unchanged
Rule(...).write("patches/name.rule")           # base64 find/replace + page gate
```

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
```

`patch` reparses the result and rejects any change to pool boundaries, string
table, descriptor count, or untouched records.

## Format coverage

Decoded:

- header (`version`, string/value/integer counts, `root_value_index`);
- interned string table;
- compact integer record pool, including raw tag-3 floats and inline floats;
- descriptor pool;
- exact byte anchors, same-size patches, and `.rule` gates.

Not decoded yet:

- the semantic `nodesById` / `connectionsById` object model and the nested
  property-map grammar. The connection tuple layout is known
  (`source id`, `source pin`, `target id`, `target pin`), but mapping tuple
  positions to node/property names still needs the unpacked object grammar.
- the engine's BV2 loader is at `0x1401c91f0` in the 454,618,616-byte build;
  it validates the variant type range and is the starting point for a full
  object decoder.

The local research tool `~/.local/RaymanLegendsAssetExtract/tools/snowdrop-bv2`
remains the reference for the pool findings. It is outside this repo and is
not vendored; this library is a clean-room implementation for the mod rules.

## Rules

The two cinematic rules are thin recipes over this library:

```sh
python3 tools/cinematic_zoom.py
python3 tools/cinematic_borders.py
python3 tools/generate_golden_metadata.py --assets ./game_assets
python3 tests/test_rules_golden.py --assets ./game_assets
```

Synthetic coverage is in `tests/test_bv2_synthetic.py` and is part of CTest as
`bv2_synthetic`; real-page coverage stays in the local-only golden test.
