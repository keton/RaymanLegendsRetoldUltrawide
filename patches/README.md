# Patches

This folder holds the `.rule` patches and `exe_aspect.json`, the exe aspect
patch table. Copy the whole folder next to `dinput8.dll` for a debug build.

One rule per `.rule` file: base64 `find=` and `replace=` lines plus comments.
The asset format, field offsets, and enum values are in
`../docs/phoenix_format.md`. For finding a target and generating a tested rule,
start with `../docs/rule_workflow.md`.

## Current onboarding rules

The three installed rules change the baked `AspectRatio` enum from `Width` to
`Height` and leave `Scale` at 1.0.

## Format

```
# OnboardingGenericPrompt [ContainerWidgetInstance]
# aspect_ratio: Width -> Height
find=<base64 of the bytes to find>
replace=<base64 of the bytes to write>
```

- `find` and `replace` must decode to the same nonzero length.
- Every occurrence on a page is replaced.
- Lines starting with `#` and blank lines are ignored.
- The debug DLL loads `patches\*.rule` next to the DLL.
- The release DLL bakes these files at build time via `tools/bake_rules.py`
  into the build tree (`build/linux-mingw/generated/rules_baked.h`); it does not
  read the folder.

A rule must match inside one decompressed page; `phoenix_graph.py rule` refuses
an anchor that crosses the 64 KiB page boundary.

Patch the **baked `PHXS` graph**, not the source JSON. Keep only one rule per
widget: anchors include the transform and layout fields, so two rules for the
same widget overlap and the second stops matching. Generate one rule with every
desired field, or replace the old rule.

Validate a rule against a dump before using it:

```
python3 tests/test_rule.py --page <dump> --rules-dir patches --apply
```

`test_rule.py` applies rules in order to the current buffer and exits nonzero
unless each rule matches exactly once. Overlapping rules therefore fail instead
of being silently skipped.
