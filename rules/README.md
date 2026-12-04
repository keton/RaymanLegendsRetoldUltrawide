# Rule files

One rule per `.rule` file. The files are text-safe: the byte strings are
base64, and comments document the source change.

## Current onboarding rules: 32:9 only

The three installed rules are a static `Scale` 1.0 -> 0.5 (a 50% scale). That
is correct at 32:9 only; at 21:9 the prompts are about 34% too small. This is
a deliberate interim fix, not a proper aspect-independent one. The proper fix
is the baked `AspectRatio` enum (`Width` -> `Smallest`/`None`), which is not
mapped yet, or a runtime aspect-aware scale.

```
# PHS_HUD_OnboardingPrompt / OnboardingGenericPrompt
# Baked PHXS transform: Scale 1.0 -> 0.5 for 32:9
find=<base64 of the bytes to find>
replace=<base64 of the bytes to write>
```

- `find` and `replace` must decode to the same nonzero length.
- Every occurrence on a page is replaced.
- Lines starting with `#` and blank lines are ignored.
- The debug DLL loads `rules\*.rule` next to the DLL.
- The release DLL bakes these files at build time via `tools/bake_rules.py`
  into `src/rules_baked.h`; it does not read the folder.

Patch the **baked `PHXS` graph**, not the source JSON. A `.fruit` manifest
names the baked file; the graph stores widget transforms as plain little-endian
floats. Use the transform as the anchor, as the installed onboarding rules do.

Validate a rule against a dump before using it:

```
python3 tools/test_rule.py --page <dump> --rules-dir rules --apply
```
