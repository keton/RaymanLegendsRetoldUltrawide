# Boot flow and the intro skip

`patches/game_fastboot.rule` removes the Snowdrop and Ubisoft logo videos from
the boot sequence. It forces the branch the game already takes when the
platform reports a fast boot. The videos and their connections remain
untouched, and the loading window, spinner, and level-load wait still happen.

## The asset

`steambot/ui/graphs/ui_loadingscreen_boot.muigraph` is one FFBV2 asset with
five graph values:

| Value | Role |
|---:|---|
| 329 | Top-level graph. Starts the loading graph and the init graph. |
| 274 | Init graph. Writes `LogoTrain` and `BootFlowIndex`. |
| 252 | Loading window. Owns the `MultiSelectExecute` stage selector. |
| 174 | Epilepsy-warning window. Advances `BootFlowIndex` after its timer. |
| 244 | Logo player. Plays one `LogoTrain` entry and advances the index. |

Node IDs below are from the tested retail build. Find nodes by `type` and
property values when the game updates; do not rely on the IDs surviving.

## Variables and flow

| Variable | ID | Type | Default |
|---|---:|---|---|
| `BootFlowIndex` | 263 | integer | `0` |
| `Epilepsy Warning time` | 551 | float | `1024.0` |
| `LogoTrain` | 911 | File Path array | two empty paths |
| `Show Black Screen` | 947 | bool | true |

The top-level graph starts two groups. The init group runs graph 274, which
sets `LogoTrain` to the two WebM paths and sets `BootFlowIndex` to the
fast-boot constant when the platform asks for a fast boot:

```text
BootFlowIndex = fastboot ? 12 : 0
```

The loading graph runs graph 252. Its `native:MultiSelectExecute` node 940
takes `BootFlowIndex` on input pin 1 and uses it as the stage selector:

```text
pin 2   -> group 945 -> graph 174   warning window; BootFlowIndex += 4
pins 3/4 -> group 946 -> graph 244   logo player; index - 4 selects the WebM,
                                     then BootFlowIndex += 1
pin 5   -> sequence 944              spawn ui_loadingscreen.muigraph and
                                     wait for UILoadingLevelDone
pin 10000 -> shared true constant    role not decoded
```

The subgraphs report completion back to the same pins, so the selector decides
which window runs next; direct graph-to-graph edges are not the link. Earlier
work modeled the flow as a chain of windows and missed this stage model, where
the warning, logo, and loading windows attach to one selector and
`BootFlowIndex` is the stage counter. Readable pin names and a timing table for
the selector are absent from the graph.

The loading spinner is a separate spawned UI graph,
`steambot/ui/graphs/ui_loadingscreen.muigraph`. Node 943 spawns it, and node
942 (`UILoadingLevelDone`) reports that the level load finished. This explains
why the old crash hack still reached the game menu: the spinner and the level
loading pipeline do not depend on the logo window finishing.

The old `intro_skip.rule` replaced the logo `UI:WebmMovie` with an inert
comment, and `intro_skip_wait.rule` rewired the parent inputs to
`UILoadingLevelDone`. Both were removed once the fast-boot branch was tested.

## The fast-boot branch

Graph 274 contains:

```text
9081 SB_FirstParty_GetFastBootRequested
  |
9082 internal:TypeSelectByLabel  label = Comparison/Select
  |-- 9084 native:Constant integer 12   (true branch)
  |-- 9085 native:Constant integer 0    (false branch)
  |
725 internal:VariableNode  set varId 263 (BootFlowIndex)
```

The engine supplies the request; the graph treats a true result as the
fast-boot path. The 12 is the game's own stage value for that path, so using it
avoids guessing what any selector pin means.

The rule makes the false branch return 12 too. Node 9085's value is a shared
value-table container; several other nodes reference the same integer-zero
container, so editing that container would change window and movie parameters
as well. The rule instead points only node 9085 at the existing integer-12
container:

```text
node 9085 value reference: 168 -> 272
value 168: native:Constant { value: 0,  valueType: integer }
value 272: native:Constant { value: 12, valueType: integer }
```

The reference tokens are `687` and `1103`, both two-byte encodings, so the edit
stays inside the fixed page:

```text
find=PRG9Cg==        bytes 3d11 bd0a
replace=PRE9EQ==     bytes 3d11 3d11
page=7538,6173
```

The first two bytes are the adjacent reference for node 9084; the second
reference is the one that changes. The four-byte anchor is unique in the asset,
and the rule passes the same-size and pool-integrity checks in
`tools/bv2/patch.py`.

## Why the format can be trusted

The FFBV2 grammar was checked against the engine loader at RVA `0x1401c91f0`
in the 454,618,616-byte build, not only against another parser:

- the magic and version check;
- integer-pool entries store `length = token >> 1` and `flag = token & 1`;
  storage advances by `length + 1`;
- value type `token >> 1`, maximum `0x1b`, with type 0/1 as the container;
- container header `array_count, pair_count` and the `2 + array + 2 * pair`
  span check;
- string, value-reference, and literal token tags;
- the scalar size table at RVA `0x53d2ea8` holds `1,2,1,1,4,4,3,3,2,2,4,4,4`;
- the root-token checks.

Those checks match `tools/bv2` exactly. The same parser was also compared with
the community `snowdrop-bv2` parser on 9,194 extracted FFBV2 files with no
mismatch; that comparison is corroboration, not the source of the format.
The engine loader does not name the `MultiSelectExecute` pins, which is why the
rule uses the game's constant instead of reconstructing the pin mapping.

## Verification

The rule has two tests:

- `tests/test_rules_golden.py` checks the page hash, one match at offset 6173,
  and the patched page hash.
- `tests/test_boot_fastboot.py` reloads the patched graph and requires exactly
  one integer constant to change from `0` to `12`, with the selection node
  still present.

The rule was also played in the retail game: the logo videos no longer appear
and the loading screen still covers the level load.

## Regenerate after a game update

The asset is local-only research material. Do not commit it.

```bash
python3 tools/bv2_tool.py values \
  game_assets/steambot/ui/graphs/ui_loadingscreen_boot.muigraph \
  --type native:Constant
python3 tools/generate_golden_metadata.py --assets ./game_assets
python3 tests/test_rules_golden.py --assets ./game_assets
python3 tests/test_boot_fastboot.py --assets ./game_assets
```

If the update changes the node IDs or the value-table layout, locate the
fast-boot select again by node type and verify that the true branch still uses
the same stage value before rebuilding the rule.
