# Rule workflow: widget name to tested asset patch rule

Entry point when the task starts as "I have an interesting widget name" or
"this HUD element is wrong at 32:9". The format reference is
`docs/phoenix_format.md`; the tool is `tools/phoenix_graph.py`.

Rules are byte replacements in decompressed pages. The runtime never reads the
source JSON, so every edit below targets the baked `PHX*` tail. Two hard
constraints follow from the loader: the replacement must keep the page length,
and the match must sit inside one decompressed page.

## 1. Find the asset

Start from the widget or scene name and search the extracted tree.

```bash
ASSETS="./game_assets"   # extracted asset tree, local developer only
GAME="./game_data"       # game install, local developer only
TOOLS="./tools"

rg -l 'OnboardingGenericPrompt|PHS_HUD_OnboardingPrompt' "$ASSETS"
```

`game_assets` and `game_data` are symlinks that exist only in a local
developer tree; a clean clone and CI have neither. Point `ASSETS`/`GAME` at
your own extraction and install when the symlinks are missing.

Two kinds of hit matter:

- A `.pnxscene` file is a text manifest. Read its `myDataFile` line; that is
  the exact `steambot/baked/phoenix/assets/<guid>.pnxgamedata` path.
- A `.pnxgamedata` file is the SDPX container itself, and is the target.

Use `myDataFile`, not `myGuid`. The manifest GUID is byte-reordered and does
not match the filename; the filename GUID matches the scene JSON `ObjectID`.

If the asset is not extracted, use the
[Rayman Legends Retold Galanthus fork](https://github.com/keton/Galanthus/tree/dev/RaymanLegendsRetold)
by its SDPX asset path. Live dumps only keep the SDPX chunk and chunks carrying
a `PHX*` tail magic, so concatenating dump pages rebuilds the asset only when
it has no middle chunks (as in the onboarding sample). Middle JSON chunks of a
larger asset are not dumped; extract the asset instead.

Validate the target before editing:

```bash
python3 "$TOOLS/phoenix_graph.py" list "$ASSET"
```

A `SceneTemplate` (`PHXSC`) contains widget instances. A
`ContainerWidgetTemplate` (`PHXWI`) is a reusable widget tree. The same widget
can appear in both, so prefer the asset the bug actually renders.

Widgets inside `GroupTemplate` objects are stored outside the root
`WidgetInstances` array. `list` prints them after the root widgets with a
`[group]` prefix, and `patch`/`rule` accept their names. Their source JSON
`Groups` entry is what lets the tool find the baked record.

## 2. Inspect the widget

```bash
python3 "$TOOLS/phoenix_graph.py" list "$ASSET"
python3 "$TOOLS/phoenix_graph.py" dump "$ASSET" -o /tmp/model.json
```

`list` prints class, Scale, AnchorPoint, repositioning, resizing, and
AspectRatio. Root widgets come first; widgets inside `GroupTemplate` records
follow with a `[group]` prefix. `dump` adds `values_offset`, `record_offset`,
`alpha_offset`, `visible_offset`, and the nested property/component values for
both kinds.

`record_offset` is the start of the object header (GUID, class CRC, bit count,
presence mask); `values_offset` is the first value after the mask. Generated
rules start at `record_offset`; the older 40-byte transform rules start at
`values_offset`. See section 5.

Decide which field is wrong:

- The element is the wrong size at every aspect ratio: Scale.
- The element is the right shape but wrong under ultrawide: AspectRatio or a
  LayoutMetrics field.
- The element is in the wrong place only at non-16:9: AnchorPoint or
  repositioning.
- Text or image content is wrong: likely outside the modeled prefix; see
  section 7.

Full records are decoded for `ContainerWidgetInstance` and `GroupInstance`.
`ImageWidgetInstance` and `LabelWidgetInstance` share the same prefix, so
Scale and layout edits work, while their class-specific tails are opaque.

## 3. Field locations and enums

Field offsets are relative to the widget's `values_offset`; the full table,
encodings, and all enum tables (including `AspectRatio`, `AnchorPoint`, and
`LayoutMetrics`) are in
[`phoenix_format.md`](phoenix_format.md#widget-property-order). They are not
repeated here.

The generated anchor starts at `record_offset` and ends after AspectRatio; for
the move/Murphy onboarding container widgets that is 90 bytes (25-byte object
header plus the 65-byte value prefix). The generic onboarding scale rule ends
after Scale instead, so its anchor is shorter.

After AspectRatio the record contains variable nested objects. Use the
`alpha_offset`, `visible_offset`, and similar fields from `dump` rather than
hardcoding those positions.

Do not search and replace a float such as `1.0` globally. The same value
appears in transforms, ColorTint, AlphaTint, and nested values. Use the widget
record or the generated rule, which anchors on the widget GUID.

## 4. Test the edit on the asset

```bash
python3 "$TOOLS/phoenix_graph.py" patch "$ASSET" \
  --widget OnboardingGenericPrompt \
  --scale 0.5 0.5 1 \
  -o /tmp/test.pnxgamedata

python3 "$TOOLS/phoenix_graph.py" list /tmp/test.pnxgamedata
python3 "$TOOLS/phoenix_graph.py" roundtrip "$ASSET"
```

`patch` supports `--scale`, `--aspect-ratio`, `--anchor-point`,
`--x-repositioning`, `--y-repositioning`, `--width-resizing`,
`--height-resizing`, `--alpha-tint`, and `--visible`.

The shipped generic-prompt rule uses scale, not an aspect change; changing that
container's aspect ratio broke the dragon boss sequence. See
[`sequence_breaks.md`](sequence_breaks.md).

For a page-level test, the absolute offset inside the full SDPX container is:

```text
20 + jsonSize + values_offset + field_offset
```

The loader dumps decompressed chunks with a 65536-byte maximum; the final chunk
can be shorter. Convert an absolute SDPX offset to a chunk with
`page = offset // 65536` and `page_offset = offset % 65536`. For the onboarding
asset, page 2 starts at absolute `0x10000`, so subtract `0x10000` from the
absolute offsets. `tests/test_rule.py --page` expects one decompressed chunk,
not the full asset.

Keep the replacement the same length as the match.

`phoenix_graph.py rule` refuses an anchor that crosses a 65536-byte page
boundary; such a rule could never match one decompressed page.

## 5. Emit the rule

```bash
python3 "$TOOLS/phoenix_graph.py" rule "$ASSET" \
  --widget OnboardingGenericPrompt \
  --scale 0.5 0.5 1 \
  -o "./patches/onboarding_generic_scale.rule"
```

The generated anchor covers the widget ObjectID, class CRC, bit count, presence
mask, transform, and layout enums through Scale. It is unique in the asset and
same-length. `rule` rejects non-unique anchors, edits that do not change
the anchor, and anchors that cross a page boundary. It also emits
`page=<length>,<offset>`: the decompressed page containing the record and the
offset of the anchor inside it. The loader uses that gate to skip pages without
scanning them. The values come from the asset's own uncompressed stream, so a
recompressed or differently packed copy of the same game data keeps working;
a re-baked asset changes them and the rule must be regenerated.

The earlier 40-byte transform form is historical; see
[`file_formats.md`](file_formats.md) and [`phoenix_format.md`](phoenix_format.md).
`rule` does not emit it.

The command supports fields inside that anchor: Scale, AspectRatio,
AnchorPoint, and the four LayoutMetrics fields. Alpha and Visible are written
after the anchor, so `rule` refuses them; either extend `make_rule` in
`phoenix_graph.py` to end at `activate_offset`, or build the anchor manually
from `dump` offsets.

A generated anchor includes both Scale and AspectRatio. Two separately
generated rules for the same widget therefore overlap: applying one changes
bytes that the other's `find` requires, so the second stops matching. Generate
a single rule with every desired field, or keep only one rule per widget.

`tests/test_rule.py` applies rules sequentially to the current buffer and fails
unless every rule for that page matches exactly once. Rules whose `page=` gate
names a different page length are skipped, so one dump can be checked against
the full `patches/` directory. It exits nonzero on a no-match or a
multiple-match, so an overlapping rule set fails instead of silently doing part
of the work. It still validates only one page.

Name the file for the scene, widget, and field, and keep the generated comment
header accurate about the source value and the new value.

## 6. Verify before shipping

1. `phoenix_graph.py roundtrip <patched>` still reports exact bytes.
2. Apply the rule to the relevant dump page and run
   `tests/test_rule.py --page <dump> --rules-dir patches --apply`.
3. Confirm the rule matches exactly once and that its `page=` gate agrees with
   the dump length and offset. The debug DLL log prints `hits=1 off=...` and
   lists each rule's `page=<len>,<off>` (or `ungated`).
4. Hand-built rules only: check the match does not straddle two decompressed
   pages. `phoenix_graph.py rule` already rejects page-crossing anchors.
5. Test in game one rule at a time, and prefer an enum fix over a static Scale
   when the bug depends on aspect ratio. Both DLLs bake `patches/*.rule` at
   build time, so rebuild and copy the DLL after each rule edit.
6. Generate the rule's golden metadata and run the local check:
   ```
   python3 tools/generate_golden_metadata.py --assets ./game_assets
   python3 tests/test_rules_golden.py --assets ./game_assets
   python3 tests/test_rules_semantic.py --assets ./game_assets
   ```
   Every rule must have `tests/data/golden/<name>.json`. The runner verifies
   the asset page hash, the rule's hit/offset, and the page hash after all
   rules for that page. It fails on a missing or extra metadata file, so a new
   rule is not covered until its metadata exists. The semantic test then
   applies each rule to the full asset and requires the widget named in the
   rule header to change as documented, so a rule that patches the wrong bytes
   cannot pass. The semantic test understands `aspect_ratio` headers only;
   extend it when the rule edits another field (section 7). Without an
   extracted tree both skip; CI never needs game data.

## 7. When the field is not modeled

The modeled prefix fields (see `phoenix_format.md`) cover the common layout
fields. For anything after AspectRatio, extend the library instead of guessing:

1. Compare two assets whose source JSON differs in that field.
2. Identify the class CRC with `zlib.crc32(ClassName)`.
3. Parse the object grammar in `docs/phoenix_format.md`: class CRC, bit count,
   mask, values; `02 00` nested objects; varint strings; class+GUID references.
4. Add the field to `Widget`, parse it, encode it, and update
   `tools/verify_phoenix.py`.
5. Re-run the full corpus verifier.
6. Extend `tests/test_rules_semantic.py` for the new field. It currently reads
   only `aspect_ratio: old -> new` headers and skips rules without one, so a
   rule for Scale, AnchorPoint, LayoutMetrics, Alpha, or Visible needs its own
   header parse and before/after check. Otherwise the rule is only
   golden-matched, not proven to change the intended field.
7. Regenerate the golden metadata after the rule is final; see step 6 above.

The opaque parts are the tail header/type table and the scene-level array glue
between root widgets. `GroupTemplate` widgets are found from the source JSON
`Groups` arrays and parsed with the same widget parser, so their prefix fields
can be patched; their class-specific tails remain opaque. Preserve those bytes;
do not try to rebuild them.

## Worked example

`OnboardingGenericPrompt` resolves as follows:

```text
rg -l 'OnboardingGenericPrompt' assets
  -> .../assets/steambot/baked/phoenix/assets/dc816b5f-....pnxgamedata

phoenix_graph.py list <asset>
  -> OnboardingGenericPrompt [ContainerWidgetInstance] aspect=Width scale=[1,1,1]

phoenix_graph.py rule <asset> --widget OnboardingGenericPrompt --scale 0.5 0.5 1
  -> record anchor through Scale
     record_offset = 1493 (tail+0x5d5)
     absolute SDPX offset 0x1DFCE
     page-2 offset 0xDFCE (page 2 starts at absolute 0x10000)

The older 40-byte transform rules start at values_offset instead:
  values_offset = 1518 (tail+0x5ee)
  absolute SDPX offset 0x1DFE7
  page-2 offset 0xDFE7
```

The installed onboarding rules: the generic prompt uses the record form at
`0x5d5` and changes Scale to `[0.5, 0.5, 1]`; the move and Murphy prompts use
the 90-byte form at `0x6eb` and `0x7f8` and change AspectRatio from Width to
Height. The generic prompt keeps `AspectRatio_Width` because changing it broke
the dragon-boss sequence. The earlier 40-byte form at values offsets `0x5ee`,
`0x704`, and `0x811` changed Scale.

## Fixing rules after a game update

A game update usually grows the SDPX JSON payload, which shifts the baked
`PHX*` tail inside the asset. Widget bytes often stay identical, but every
downstream `page=<len>,<off>` gate and golden metadata entry becomes stale.
Do not edit rule offsets by hand; regenerate from the new asset.

1. Re-extract the new game assets into `./game_assets` with the Galanthus
   fork described in `file_formats.md`. Optionally keep the previous
   extraction beside it for comparison.
2. Run the local golden test:

   ```
   python3 tests/test_rules_golden.py --assets ./game_assets
   ```

   It reports `PASS`/`FAIL` for every rule and lists all unmatched rules at the
   end. A `[asset changed since metadata]` note means the page hash moved;
   rules whose gates still match pass and need no edit, while rules whose page
   length or offset moved fail with `no match`.
3. For each failed rule, read its header comment (`Widget [Class]`,
   `# aspect_ratio: old -> new` or `# scale ...`) and the asset/chunk in
   `tests/data/golden/<rule>.json`. Inspect the new asset:

   ```
   python3 tools/phoenix_graph.py list <asset>
   python3 tools/phoenix_graph.py dump <asset> -o /tmp/model.json
   ```

   `dump` gives `record_offset`; absolute SDPX offset is
   `20 + jsonSize + record_offset`, chunk is `offset // 65536`, page offset is
   `offset % 65536`. A changed chunk number means the tail crossed a 64 KiB
   boundary (common when the JSON grew). If the asset page changed but the
   widget's find bytes still appear once at a new offset, the update only
   shifted the tail. If the widget's serialized values changed, the rule's
   `find`/`replace` need regenerating too.
4. Regenerate the rule with the same widget and documented field value:

   ```
   python3 tools/phoenix_graph.py rule <asset> \
     --widget <WidgetName> --aspect-ratio Smallest \
     -o patches/<rule_name>.rule
   ```

   Use the header's field and new value (for example `--aspect-ratio Smallest`
   for `None -> Smallest`, or `--scale ...`). The command emits the anchor,
   updated `find`/`replace`, header page comment, and `page=` gate, and
   refuses non-unique or page-crossing anchors.
5. Regenerate golden metadata for the whole tree:

   ```
   python3 tools/generate_golden_metadata.py --assets ./game_assets
   ```

   It rewrites asset/chunk/page hash/offset/patched hash entries, writing only
   metadata files for confirmed single matches. Commit the updated `.rule`
   files and matching `tests/data/golden/*.json` together.
6. Verify and play-test:

   ```
   python3 tests/test_rules_golden.py --assets ./game_assets
   python3 tests/test_rules_semantic.py --assets ./game_assets
   ./build.sh
   ```

   Golden must report `OK: real-page golden`; semantic must confirm every
   documented field changed. If the golden report format or diagnostics
   changed, update the synthetic golden cases in `tests/test_rule_synthetic.py`
   as well.

Title update v2 was fixed this way: all six failing rules had identical
`find`/`replace` bytes and only stale page gates. The shop and Kung Foot assets
shifted within their chunk; the Lums counter asset's JSON grew enough to push
its tail from chunk 2 into chunk 3.

## Limits to keep in mind

- Same-length edits only; changing a name, string, or array length shifts every
  later offset and is not a valid page rule.
- Rules are tied to the current game build. Re-extract and regenerate after a
  game update.
- `ImageWidgetInstance` and `LabelWidgetInstance` class-specific tails,
  non-empty `Effects`, and the `ColorType` AnyValue payload are not modeled.
- The installed rules use Scale `0.5` for the generic onboarding button
  prompt, `AspectRatio_Height` for the move/Murphy onboarding prompts,
  `AspectRatio_Smallest` for the stretched HUD/prompt fix, and
  `AspectRatio_None` for the full-screen loading fades so they stretch over the
  whole wide screen. Play-test after regenerating on a game update.
- A `GroupTemplate` widget is exposed only when the source JSON has the
  matching `Groups` entry; the baked tail alone is not walked.
- The full verifier is `tools/verify_phoenix.py`; run it after any tool change.
