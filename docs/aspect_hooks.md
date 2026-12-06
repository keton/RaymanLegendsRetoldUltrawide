# Aspect-ratio hooks

The DLL applies the universal aspect-ratio fix with three SafetyHook mid-hooks.
The game exe is not modified on disk, there is no fixed offset table, and no
code caves are written.

## Sites

The hooks are located by byte patterns in the mapped game image. Each pattern
must match exactly once; a missing or ambiguous match skips the aspect fix and
leaves the game unpatched.

| site | pattern | current RVA |
|---|---|---|
| projection | `c5 fa 10 0d ? ? ? ? c5 f2 5e d0 c5 ea 59 9e 04 01 00 00` | `0x1bbf153` |
| scale | `c5 fa 59 ee c5 52 5e 8e 04 01 00 00` | `0x1bbf7d0` |
| border (je at +4) | `83 79 0c 00 74 4b 48 83 c1 0c e8 ? ? ? ? c5 fa 7e 46 20` | `0x45574eb` |

`?` is one wildcard byte in `hooking.patterns`.

## What each hook does

- projection: the site loads `1.0` into `xmm1`; the next instructions divide by
  the `tanf()` result and multiply by the aspect at `[this+0x104]`. The callback
  multiplies `xmm0` by `aspect * 9/16` before the replaced instruction runs.
- scale: the site multiplies by the `tanf()` result and divides by the aspect.
  The same callback scales `xmm0`, and the replaced instructions then compute
  the corrected values.
- border: the original patch turned `je` into `jmp`. The callback sets ZF, so
  the hooked `je` always branches.

SafetyHook copies and relocates the replaced instructions, including
RIP-relative operands, so no hand-written trampoline or code cave is needed.

## Installation

`ensure_aspect_hooks` runs in `DllMain` right after the zstd hook, and is
retried on the first zstd decompression. The vendored SafetyHook patches code
under a vectored-exception trap instead of suspending threads, so the first
attempt is safe under the loader lock; the retry only covers a packer that
decrypts or copies the code after `DllMain`. The zstd signature scan
immediately before it has already faulted the image pages in, so the three
pattern passes reuse those pages.

The three hooks are created disabled. If all patterns matched and every hook
was created, they are enabled together; on any failure the partial set is
destroyed and the game runs unpatched.

Log lines:

```
aspect: ok p=<hex> s=<hex> b=<hex>
aspect: skipped (matches p=<n> s=<n> b=<n>)
aspect: skipped (hook creation failed)
```

## Updating for a new game build

1. Run `python3 tests/test_signature.py aspect` (or `ctest -R aspect`). It
   reads the patterns from `src/aspect_ratio_fix.cpp`, rebuilds the mapped
   image, and requires one match per site. Without `./game_data` it prints
   `SKIP`.
2. If a pattern no longer matches, locate the new site and update the pattern
   in `src/aspect_ratio_fix.cpp`. Keep RIP-relative and call displacements as
   `?` wildcards; the surrounding opcodes are the stable part.
3. Rebuild and check `aspect: ok p=... s=... b=...` in `dinput8_log.txt`.
4. Confirm the projection at 32:9 and the border behaviour in game.

## SafetyHook source

`external/safetyhook` is the v0.7.0 amalgamated release with Zydis
(`safetyhook-amalgamated-zydis.zip`): `safetyhook.cpp`, `safetyhook.hpp`,
`Zydis.c`, `Zydis.h`, plus the upstream license. It is compiled directly into
the DLL; there is no submodule or configure-time download.

`safetyhook.cpp` is compiled with `-fno-exceptions`. SafetyHook reports errors
with `std::expected` and never throws; without the flag Clang emits a
13-byte `_ZTSSt9exception` COMDAT that conflicts with GCC's padded 16-byte one
in the mingw `libstdc++.a`, which the linker reports as a duplicate section.

## Risks

- These are compiler-generated sequences. A real recompile can change them,
  especially the register allocation around `tanf()`. The wildcarded site
  patterns survive layout changes but not changed instruction selection.
- The border hook assumes the matched `je` is the only branch that needs
  forcing; the 20-byte pattern keeps it anchored to the right comparison.
