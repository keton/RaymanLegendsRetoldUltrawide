# CI

Workflow: `.github/workflows/build.yml`. It runs on Ubuntu, cross-compiles the
two Windows DLLs with clang + mingw-w64, and runs both C tests under Wine.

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
rules/
```

Branch artifacts are retained 90 days. Tag releases attach the two DLLs and
the zip; the draft keeps the same files permanently once published.

## Local reproduction

```
./build.sh                      # version 1.0
APP_VERSION=v1.2.3 ./build.sh   # tag-like version
```

The build auto-detects the mingw import library path for Fedora
(`/usr/x86_64-w64-mingw32/sys-root/mingw/lib`) or Ubuntu/Debian
(`/usr/x86_64-w64-mingw32/lib`).

## Releasing

1. Push the branch and confirm the build artifact.
2. Tag the commit: `git tag v1.2.3 && git push origin v1.2.3`.
3. Open the draft release, check the DLL banner/zip name, and publish.

The workflow needs `contents: write` for the release job; it uses the default
`GITHUB_TOKEN`, no extra secret. The `build` job is read-only.

## Current limitation

The onboarding prompt rules are a static 32:9 scale. The aspect-ratio patch is
correct at 21:9, but the prompts are smaller than intended there. This is a
release note in the draft and is documented in the README known issue.
