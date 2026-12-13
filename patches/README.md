# Patches

This folder holds the `.rule` patches. Both DLLs bake them at build time; do
not copy this folder next to the game.

One rule per `.rule` file: base64 `find=` and `replace=` lines plus comments.
The asset format, field offsets, and enum values are in
`../docs/phoenix_format.md`. For finding a target and generating a tested rule,
start with `../docs/rule_workflow.md`.

## Current rules

The rules cover a few different situations:

- **Too big, correct shape.** The `OnboardingMove` and
  `OnboardingMurphyHalfJoycon` prompts use `AspectRatio_Width`, so their size
  follows the screen width (about 2x too large at 32:9). They change `Width`
  to `Height`.
- **Generic button prompt: keep the aspect ratio.** The shared
  `OnboardingGenericPrompt` container must keep `AspectRatio_Width`; changing
  it to `Height` moved the prompt's bounding box and broke the dragon boss
  sequence transition. It keeps the aspect ratio and is scaled to `0.5` on X/Y
  instead. The trigger geometry stays put; only the visible prompt shrinks.
  See [`docs/sequence_breaks.md`](../docs/sequence_breaks.md) for the
  diagnosis and the untested child-scaling theory.
- **Correct size, stretched shape.** HUD widgets and prompt groups with
  `AspectRatio_None` are scaled independently on X and Y, so glyphs and button
  icons stretch at wide aspects. They change `None` to `Smallest`, which uses
  the smaller axis (height at 16:9 and wider) and leaves the height unchanged.
- **Full-screen overlay leaves the sides.** The loading fade images use
  `AspectRatio_Smallest`, so at wide aspects the 16:9 quad is height-scaled and
  the sides stay uncovered. They change `Smallest` to `None`, which stretches
  the oversized white quad to the full screen. At 16:9 both enums scale the
  same, so the fade is unchanged there.

The lums wallet, shop prompt, end-level score numbers, and end-level prompt
list are in this second group. The end-level prompt list lives in a
`GroupTemplate`, not in the root widget array; `phoenix_graph.py list` prints
such widgets with a `[group]` prefix and `rule`/`patch` accept them.

The Kung Foot Evo prematch menu (`PHS_Menu_KF_Prematch`) is the same case: its
title, button list, fake start-match line, and exit prompt were all
`AspectRatio_None`, so every glyph stretched at 32:9. Four
`kungfoot_prematch_*_aspect.rule` files change them to `Smallest`. The
screen-transition and border utilities keep `None` because they are full-screen
overlays.

- **Reward popup backdrop leaves the right side.** The shared reward popup
  backdrop in `PHW_Popup_CommonVisual` is authored 350 units left of the
  screen centre. At 32:9 that stops its right edge before the window edge and
  exposes the grey background during the intro tween. Two rules set the
  square backdrop's `Position` and the circle backdrop's
  `PositionTween.EndPosition` back to `0` on X, so the backdrop stays centred
  and covers the window. Both rules target `PHW_Popup_CommonVisual`, which is
  shared by the reward popups. The tint quad inside the shared
  `PHW_Generic_BG_Screen` is still about 0.8% narrower than the window at
  32:9, leaving a bright stripe at the right edge; `popup_tint_width.rule`
  widens `ColorBackground` by 1.7% so the tint reaches the edge.

- **Prerendered cutscenes keep their cinematic letterbox.** The fullscreen webm
  sequence graph is `steambot/ui/graphs/ui_fullscreen_webmsequenceplayer.muigraph`.
  Its root `UI:CustomRectSimple` node stores a float3 scale of `1,1,0`; the
  movie is fitted inside a 16:9 canvas and the cinematic frame is about
  `2.03:1`, so black bars remain above and below. `cinematic_webm_zoom.rule`
  changes both scale components to `2.03 / (16/9) = 1.141875`, which makes the
  active frame fill the screen height and leaves the side bars. The rule is a
  same-size patch on the graph's single decompressed page (`page=2599,2269`).
  It is intended for 21:9 and 32:9; on a 16:9 screen the cinematic sides are
  cropped. Some sequences also use
  `steambot/ui/graphs/ui_screen_sequenceutils.muigraph`, whose compound default
  `Bar Size % (0-1)` is `0.125`; that draws the black cinematic border overlay
  over the movie. `cinematic_bars_zero.rule` changes the default to `0.0`
  (`page=4963,2829`) so the scaled movie is visible behind where the border
  used to be. Sequences that feed their own bar size keep it. Regenerate the
  zoom value after measuring a different active aspect:

  ```
  python3 tools/cinematic_zoom.py --active-aspect 2.03
  python3 tools/generate_golden_metadata.py --assets ./game_assets
  ```

- **Boot logos are skipped.** `game_fastboot.rule` patches the boot loading
  screen graph `steambot/ui/graphs/ui_loadingscreen_boot.muigraph`. It forces
  the game's own fast-boot branch by changing the false input of the
  `SB_FirstParty_GetFastBootRequested` selection from `0` to `12`, the stage
  value the engine already uses for fast boot. The loading screen and its
  spinner stay in place and the level-load wait is unchanged. See
  [`docs/boot_flow.md`](../docs/boot_flow.md) for the graph evidence and the
  exact value reference.

The onboarding rules target the onboarding asset's second decompressed page:
`page=62319` at offsets 57294 (generic scale), 57572 (move), and 57841
(Murphy).

Every shipped rule also has `tests/data/golden/<name>.json`. That metadata
names the real asset page and the expected hit/offset and page hash. Generate
it with `tools/generate_golden_metadata.py`; do not write it by hand. The
golden test fails if a rule lacks metadata or a rule does not match its page.

## Format

```
# OnboardingGenericPrompt [ContainerWidgetInstance]
# scale: [1.0, 1.0, 1.0] -> [0.5, 0.5, 1.0]
# page: len=62319 off=57294
find=<base64 of the bytes to find>
replace=<base64 of the bytes to write>
page=<decompressed page length>,<offset of find in that page>
```

- `find` and `replace` must decode to the same nonzero length.
- Every occurrence on a page is replaced.
- `page=` is the rule's gate: the DLL skips a page unless its decompressed
  length equals the first value and the first 16 bytes of `find` sit at the
  second value. It is required for shipped rules; a hand rule without it scans
  every page and is logged as `ungated`.
- `page=` describes the decompressed asset's own 64 KiB page, not the SDF
  container. Recompression or a different store package of the same game data
  does not change it; a re-baked asset does, and the rule must be regenerated.
- Lines starting with `#` and blank lines are ignored.
- Both DLLs bake these files at build time via `tools/bake_rules.py` into the
  build tree (`build/linux-mingw/generated/rules_baked.h`); neither reads the
  folder at runtime.

A rule must match inside one decompressed page; `phoenix_graph.py rule` refuses
an anchor that crosses the 64 KiB page boundary.

Patch the **baked `PHX*` graph**, not the source JSON. Keep only one rule per
widget: anchors include the transform and layout fields, so two rules for the
same widget overlap and the second stops matching. Generate one rule with every
desired field, or replace the old rule.

Validate a rule against a dump before using it:

```
python3 tests/test_rule.py --page <dump> --rules-dir patches --apply
```

`test_rule.py` applies rules in order to the current buffer and exits nonzero
unless each rule for that page matches exactly once. Rules gated to a different
page length are skipped, so the full `patches/` directory can be checked against
one dump. Overlapping rules therefore fail instead of being silently skipped.
