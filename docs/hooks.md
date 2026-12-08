# Hooks

Current source: `src/main.cpp` (proxy and `DllMain`) and
`src/zstd_hook.cpp` (release zstd hook and rule engine). The debug DLL also
links `src/zstd_hook_debug.cpp`, which holds the page dumps and PATCH log.
`src/zstd_hook_debug.h` is the small interface between them; the release
build never compiles the debug file. It is a `dinput8.dll` proxy: the game
already imports `dinput8.dll`, so the DLL loads at process start and forwards
`DirectInput8Create` to `%SystemRoot%\system32\dinput8.dll`.

Two builds:

| file | rules | dumps | log |
|---|---|---|---|
| `bin/dinput8.dll` (release) | baked from `patches/*.rule` | none | short |
| `bin/dinput8_debug.dll` (debug) | baked from `patches/*.rule` | `dumps/json` | detailed |

`./build.sh` builds both through the `linux-mingw` CMake preset, bakes the
rules, and runs the CTest suite (Python synthetic tests plus the C rule and
SafetyHook tests under Wine). The proxy sources keep their C shape which is
compiled as C++23; its DLL entry points are `extern "C"`.

To use a build, copy it next to `RaymanLegendsRetold_steam.exe` as
`dinput8.dll`. Neither build reads a rules folder; edit `patches/*.rule` and
rebuild. Remove `dinput8.dll` to restore the game. The debug build writes dumps
and a long log; use the release build for play.

## Active hook: engine zstd wrapper

The patch only needs one hook. It runs after the engine decompresses an asset
page and before the loader/parser consumes the page.

| item | value |
|---|---|
| exe | `RaymanLegendsRetold_steam.exe` (454,618,616 B; previous build 446,763,512 B) |
| base | `GetModuleHandleW(0)` captured in `DllMain` |
| hook site | found by signature scan; no fixed RVA |
| signature | `41 57 41 56 41 54 56 57 55 53 48 83 ec 40 44 89 cd 4d 89 c7 89 d3 49 89 ce` (25 bytes at the entry) |
| current build RVA | `0x31d2c0`, logged as `hook: zstd ok rva=31d2c0` (previous build `0x31d380`) |
| direct callers seen | `+0x46c824` (bulk), `+0x2b2700` (previous build `+0x46c8e4`, `+0x2b26a0`) |
| decompression worker | `+0x46c750` (previous build; all RVAs move with the exe) |

The wrapper is called with:

```
rcx = src (compressed page), edx = srcSize
r8  = dst (decompressed page), r9d = dstSize
stack args 5..7 as passed by the caller
```

It decompresses into `dst`; the hook calls the original through a trampoline,
edits `dst` in place, and returns the original result. The page buffer is the
worker's freshly allocated destination (`[rsi+0x18]` in the worker), not a
scratch copy. `dstSize` is the destination *capacity*; the hook uses the
returned value as the decompressed length, so dumps and rule scans never read
the unwritten tail. The debug build logs `zstd: result=... capacity=...` for
the first page to confirm that.

### Codec routing in the decompression worker

Worker RVAs here are from the previous build and move with the exe; the zstd
wrapper row is the current build. The mod locates its hook by signature, not by
any of these RVAs. The worker selects a decompressor from the codec byte:

| codec | path |
|---|---|
| `1` | async/gpu attempt via vtable `[global 0x1486e0880]+0x18`; CPU fallback `0x1402fe960` |
| `0x13` (19) | direct CPU zstd wrapper at `0x31d2c0` in the current build — the SDPX/PHX* pages |
| `0x14` (20) | `0x31d4b0` |
| `3` | `0x31d520` |

The HUD pages observed so far are codec `0x13` and arrive through
`+0x46c824`. The async codec-`1` path is not the one being patched; do not
assume the renderer uses it for these pages.

### Install mechanics

`install_zstd_hook` scans the mapped game image with `hook::pattern` from the
`external/hooking.patterns` submodule and requires exactly one match. The
signature is the 14-byte prologue plus the four argument moves at the wrapper
entry; the prologue alone matches hundreds of functions, the full 25 bytes one.
The match address is the function entry, so no RVA is assumed.

`install_trampoline_hook` copies the 14 prologue bytes to a `VirtualAlloc` trampoline and
appends `mov rax, target+14; jmp rax`. The target is overwritten with
`mov rax, zstd_hook; jmp rax` plus NOP padding. `VirtualProtect` +
`FlushInstructionCache` are used. The hook calls the trampoline with the
original arguments.

### Failure mode

A scan that does not produce exactly one match logs
`hook: zstd SKIP (signature matches=N)` and installs nothing; the game runs
unpatched. This is deliberate: a game update must re-verify the signature.

If the signature matches but the site cannot be made writable, the log shows
`hook: install failed, VirtualProtect failed` and the trampoline is freed. A
failed allocation logs `hook: install failed, VirtualAlloc failed`.

## Supporting the next game patch

1. The aspect hooks are independent of the zstd hook; see `aspect_hooks.md`
   if the projection or border fix stops working.
2. Run `python3 tests/test_signature.py zstd` for the default exe, or add
   `--exe <path>` for another copy. It reads `zstd_signature` from
   `src/pattern_sites.h`, rebuilds the mapped image, and prints every match
   RVA. CTest runs it as `zstd_signature` and skips when game data is absent.
3. If there is no match, find the function at the old RVA (or through the
   wrapper call pattern below) and update `zstd_signature` in
   `src/pattern_sites.h`. If there is more than one match, extend the
   signature.
   Keep the signature inside the entry code and away from RIP-relative
   displacements, which move with the image layout.
4. The old function can also be found through a caller that sets `rcx=src`,
   `edx=srcSize`, `r8=dst`, `r9d=dstSize` and calls the decompressor; the
   wrapper itself calls the zstd decode with `(ctx, dst, dstCap, src, srcSize)`.
5. Rebuild the debug DLL and confirm `hook: zstd ok rva=...` in
   `dinput8_log.txt`.
6. Confirm the page path: `dumps/json` must contain an SDPX page, and the
   log must show `SDPX page=... json=... tail=...`.
7. Re-generate rules from the extracted asset tree (see `rule_workflow.md`);
   the byte anchors move with the baked graph, the rule format does not.

## What is not hooked anymore

Earlier recon stages installed extra hooks. They are removed from the source
and are not part of the release. Keep them out unless a new investigation
needs them; put investigation-only code in `src/zstd_hook_debug.cpp` (or a
separate debug source) with bounded logging.

| purpose | RVA | note |
|---|---|---|
| page function | `0x2b2570` | logged page src/dst size + codec |
| `ReadData` | `0x2b2740` | logged ctx/caller |
| VFS availability | `0xa3f8c20` | virtual path probe |
| VFS open | `0xa3d2cd0` | virtual path open |
| asset dispatcher | `0xa410ae0` | asset-loader path |
| IAT slots | `0x1a6d3b70`+ | CreateFileW/A, ReadFile, mappings, attributes, find |

The IAT hooks were used to map the SDF/DirectStorage path. The active patch
does not need file I/O hooks; dumps use a background writer thread.

## Aspect-ratio hooks

The same DLL applies the universal aspect-ratio fix through four SafetyHook
mid-hooks, independent of the zstd hook:

- the projection and scale sites scale the `tanf()` result by
  `aspect * 9/16` when the camera aspect matches the window;
- the border site forces the matched `je`;
- the game-camera site moves a hardcoded 16:9 game camera to the window
  aspect so RT shadows and the denoiser use the same projection.

The hooks are pattern-scanned and installed in `DllMain`, with a retry on the
first zstd call for a late unpack. See `aspect_hooks.md` for the patterns,
installation rules, logs, and update procedure.

## Patching semantics

- Rules are literal byte find/replace on the decompressed page, same length,
  all occurrences.
- Each rule's baked `page=<len>,<off>` gate is checked first: a page with a
  different decompressed length, or without the first 16 `find` bytes at that
  offset, is skipped without scanning. Shipped rules must carry the gate; a
  hand rule without one scans every page and is logged as `ungated`.
- Same length is required: the page size, SDPX `jsonSize`, and `tailSize` are
  fixed. To change a longer/shorter text token, compensate with JSON
  whitespace; for baked binary fields, only fixed-width fields are safe.
- A match spanning two decompressed pages is not seen. Split snippets per page.
- The hook runs on every zstd decompression. A fresh page buffer is patched
  each time; an already-patched buffer simply stops matching the find bytes.

## Logging

The log is `dinput8_log.txt` next to the DLL and is truncated each run.

- Both builds: header, hook result, aspect result, rules list (each rule with
  its `page=<len>,<off>` gate or `ungated`), first match per rule, summary.
  Target is about 12 lines per run. The hook line is
  `hook: zstd ok rva=<hex>` or `hook: zstd SKIP (signature matches=N)`. The
  aspect result is the `aspect ratio fix: installed ok` header followed by one
  line per hook with its RVA, or `aspect ratio fix: NOT installed` and why. If
  the `DllMain` attempt fails, the retry logs its aspect lines during the first
  zstd call instead. The shutdown summary also has
  `gate: passed N/M rules`; the debug build additionally lists each gated rule
  that matched no page in that run.
- A `match:` line uses
  `match: [index] name page=<fnv64> hits=N off=<page offset>`.
- Debug: adds one `SDPX` line per SDPX page, one `PATCH` line per matching
  page, and a `dumps: json=N` summary.
- `dumps/json` holds each asset's SDPX container chunk and any chunk carrying a
  `PHX*` tail magic. Middle JSON chunks of an asset larger than 128 KiB are not
  dumped. The debug writer queues dumps and log lines to a background thread,
  so the game thread does not wait on the disk.
