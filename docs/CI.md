# CI

Workflow: `.github/workflows/build.yml`. It runs on Ubuntu, cross-compiles the
two Windows DLLs with clang + mingw-w64 through CMake, and runs the CTest
suite: the Python synthetic rule tests plus the C tests under Wine. The
checkout step initializes the `external/hooking.patterns` submodule.

## Triggers

| event | result |
|---|---|
| push to any branch | build both DLLs; upload `dinput8-build` as a workflow artifact |
| push tag `vX.Y` or `vX.Y.Z` | build; create a **draft** GitHub release named after the tag, with the DLLs and a versioned zip |

Tags are validated with `^v[0-9]+\.[0-9]+(\.[0-9]+)?$`. Any other `v*` tag
fails before the build; no release is created. Pre-release suffixes are not
supported by this pattern.

## Version

`build.sh` takes `APP_VERSION`:

- tag build: the tag, e.g. `v1.2.3`;
- branch build: `dev-<short sha>`.

It is compiled into the DLL log banner and used in the release zip name:

```
Rayman Legends Retold Ultrawide Fix v1.2.3 release
RaymanLegendsRetoldUltrawideFix-v1.2.3.zip
```

The release `tag_name` and `name` are the pushed tag, so the version matches
the tag by construction.

## Artifacts

The artifact `dinput8-build` contains:

```
dinput8.dll
dinput8_debug.dll
RaymanLegendsRetoldUltrawideFix-<version>.zip
patches/
```

Branch artifacts are retained 90 days. Tag releases attach the two DLLs and
the zip; the draft keeps the same files permanently once published. The
package's `patches/` folder is the runtime folder the debug DLL reads; it is
populated from the repo's `patches/*.rule`.

## Build system

CMake 3.28+ with the `linux-mingw` preset:

- `cmake/toolchains/mingw-x86_64.cmake` sets the Windows target, the clang C
  and C++ cross compilers, and finds the mingw headers/libraries on both the
  Fedora `sys-root/mingw` and Debian/Ubuntu layouts.
- `CMakePresets.json` fixes the build directory (`build/linux-mingw`) and the
  `Release` build type.
- `CMakeLists.txt` builds `bin/dinput8.dll`, `bin/dinput8_debug.dll`, and the
  developer-only `bin/dinput8_profile.dll` (not uploaded), and generates
  `rules_baked.h` under `build/linux-mingw/generated/` from `patches/*.rule`.
- `src/main.cpp` keeps its C shape but is compiled as C++23; the DLL entry
  points are inside an `extern "C"` block.
- `external/hooking.patterns` is a submodule. CMake compiles a build-tree copy
  whose unguarded `#define NOMINMAX` is wrapped in `#ifndef` (libstdc++ already
  defines it as 1), so the submodule checkout stays pristine. Configure fails
  loudly if the upstream file changes and the patch no longer applies.
- `external/safetyhook` is the vendored v0.7.0 amalgamated release with Zydis
  (`safetyhook.cpp`, `safetyhook.hpp`, `Zydis.c`, `Zydis.h`), compiled directly
  into the DLL. Its `NOMINMAX` defines are guarded locally and the source is
  compiled with `-fno-exceptions`; see `external/safetyhook/README.md`.
- The C tests (`c_rule`, `safetyhook`) run under Wine
  (`CROSSCOMPILING_EMULATOR` on the test targets). The Python tests
  (`rule_synthetic`, `phoenix_synthetic`, `zstd_signature`, `aspect_signature`)
  import shared code from `tests/`. `build.sh` is only a preset wrapper.

## Signature tests

`zstd_signature` and `aspect_signature` are local-only. They rebuild the
game's mapped PE image and require one match per hook signature; without
`./game_data` they print `SKIP` and exit 0. `safetyhook` is a synthetic
Windows test that checks MidHook can modify XMM registers and flags under
Wine.

## Local reproduction

```
./build.sh                      # version 1.0
APP_VERSION=v1.2.3 ./build.sh   # tag-like version
```

`build.sh` runs `cmake --preset linux-mingw`, builds, runs CTest, and prints
the DLL hashes. The same steps can be run directly:

```
cmake --preset linux-mingw
cmake --build --preset linux-mingw
ctest --preset linux-mingw
```

The build auto-detects the mingw header and import library path for Fedora
(`/usr/x86_64-w64-mingw32/sys-root/mingw/{include,lib}`) or Ubuntu/Debian
(`/usr/x86_64-w64-mingw32/{include,lib}`). The DLLs link the mingw CRT
statically; their only DLL imports are `KERNEL32.dll` and `msvcrt.dll`.

## Rule tests

CTest runs `tests/test_rule_synthetic.py` (and `tests/test_phoenix_synthetic.py`)
next to the C tests. The rule test builds a synthetic page from authored rule
bytes and covers independent rules, overlapping rules in both orders, a
no-match rule, the page-fit check used to reject an anchor that crosses a
64 KiB page boundary, and the golden runner against an authored asset tree.
It needs no game data.

The real-page golden test is local-only. Point it at the extracted asset tree:
```
python3 tests/test_rules_golden.py --assets ./game_assets
```

The manifest names the asset and a 0-based 64 KiB chunk; the test slices that
page, checks its SHA-256, each rule's hit count and offset, and the final
patched SHA-256 against `tests/data/onboarding_page_golden.json`. A live dump
still works with `--page` or `RAYMAN_DUMP_PAGE`. A game update that changes the
page fails with `unsupported page`; review the change and refresh the manifest.
Without a page or an assets tree it prints `SKIP` and exits 0, so public CI
never needs game data. The manifest contains only hashes and offsets, no page
bytes.

The hook signature checks are local-only for the same reason. CTest runs
`tests/test_signature.py` as `zstd_signature` and `aspect_signature`; it reads
the patterns from `src/zstd_hook.cpp` and `src/aspect_ratio_fix.cpp`, rebuilds
the game exe's mapped image, and requires exactly one match per pattern.
Without `./game_data` it prints `SKIP` and exits 0:

```
python3 tests/test_signature.py zstd|aspect [--exe path/to/RaymanLegendsRetold_steam.exe]
```

## Releasing

1. Push the branch and confirm the build artifact.
2. Tag the commit: `git tag v1.2.3 && git push origin v1.2.3`.
3. Open the draft release, check the DLL banner/zip name, and publish.

The workflow needs `contents: write` for the release job; it uses the default
`GITHUB_TOKEN`, no extra secret. The `build` job is read-only.

## Current rule choice

The onboarding prompt rules change `AspectRatio` from `Width` to `Height` and
leave `Scale` at 1.0. The earlier static 0.5 scale workaround is no longer
installed. See `rule_workflow.md`.
