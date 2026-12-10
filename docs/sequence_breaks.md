# Sequence breaks and the onboarding prompt

This page records the dragon-boss sequence break and the diagnostic procedure
for future sequence/cinematic failures. Read this before changing a prompt or
HUD rule that looks purely visual.

## Symptom

Rayman Legends Retold, “Breathing Fire” boss in Old Teensie Kingdom, no
cinematic skips:

1. first cinematic plays;
2. boss fight proceeds normally;
3. instead of the correct second cinematic, the short final-room cinematic
   plays early;
4. a black screen follows with game audio still running; the game does not
   advance;
5. pressing skip at the wrong cinematic lets the sequence logic continue.

Removing the `.rule` patches fixed the progression. This is a sequence-state
interaction, not a rendering-only problem.

## What was ruled out

| Build | Prompt rules | Loading fades | Bug |
|---|---|---|---|
| v0.0.6 baseline | yes | yes | yes |
| v0.0.6 minus loading fades | yes | no | yes |
| v0.0.6 minus onboarding rules | no | no | no |
| current branch, all rules except `onboarding_generic_aspect` | no generic | yes | no |
| current branch, generic prompt scaled instead of aspect-patched | scale only | yes | no (one run) |

The aspect hook itself is not the cause: the no-rules build kept the aspect
hooks and was clean. The loading-fade rules are not the cause: removing them
alone did not fix it.

## The offending rule

The rule was `onboarding_generic_aspect.rule`:

```text
OnboardingGenericPrompt [ContainerWidgetInstance]
aspect_ratio: Width -> Height
page=62319,57294
```

`PHS_HUD_OnboardingPrompt` contains `OnboardingGenericPrompt`, which uses the
`PHW_Generic_OnboardingButtonPrompt` template. It is the shared container for
generic button prompts. The “Charge attack” text is a localization line
(`Onboarding - Charge attack`); it is not a separate prompt asset.

Changing the container's `AspectRatio` from `Width` to `Height` changes its
size and, through the pivot/anchor layout, its position. In the observed bug
the prompt appeared far left instead of next to the enemy. The working theory
is that the game starts the final sequence transition when the charge-attack
prompt is considered rendered, and the aspect change moved its bounding box so
the condition became true too early.

## Current fix

`onboarding_generic_scale.rule` keeps `AspectRatio_Width` and scales the shared
container to `[0.5, 0.5, 1.0]`:

```text
OnboardingGenericPrompt [ContainerWidgetInstance]
scale: [1.0, 1.0, 1.0] -> [0.5, 0.5, 1.0]
page=62319,57294
```

The parent keeps its aspect, position, and bounding-box geometry; only the
visible prompt shrinks. The move and Murphy prompts keep their separate
`Width -> Height` aspect rules.

This was bug-free and looked correct in one test. One successful run is not a
full playthrough; keep watching other prompt and sequence situations.

## Diagnostic procedure

When a level transition, cinematic, or “wrong sequence” bug appears:

1. Reproduce without skipping and record the exact stage.
2. Remove all `.rule` files and confirm the mod is the cause. The aspect hooks
   and zstd hook may remain active.
3. Bisect in this order:
   - onboarding/prompt rules first (`onboarding_generic_scale`,
     `onboarding_move_aspect`, `onboarding_murphy_aspect`);
   - loading fade rules;
   - cinematic rules;
   - HUD, shop, and end-level rules.
4. Build only the subset under test. `cmake --build --preset linux-mingw` is
   enough; skip `ctest` when removing rules, because the golden test expects a
   metadata file per rule.
5. Check `dinput8_log.txt`: `rules: N baked` identifies the build and the
   `match:` lines show which rules were actually applied.

Diagnostic builds are cheap; a boss replay is not. Prefer a save close to the
failing transition when possible.

## Theory: scale the children, not the container

**THEORY — untested.** If the current scale rule ever reintroduces the bug,
patch the **children** of `OnboardingGenericPrompt` instead of the container:

- locate the button/text/layout child widgets under the generic prompt;
- adjust their scale/position/size;
- leave the parent's aspect ratio, position, pivot, and bounding box alone.

If the sequence trigger reads the parent's invisible bounds rather than the
visible content, this keeps the trigger geometry correct while still fixing
the visible prompt. It is recorded as the next experiment, not as a proven
fix.

## References

- Rules: [`patches/README.md`](../patches/README.md)
- Rule generation: [`rule_workflow.md`](rule_workflow.md)
- Asset format: [`phoenix_format.md`](phoenix_format.md),
  [`file_formats.md`](file_formats.md)
