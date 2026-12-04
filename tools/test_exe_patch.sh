#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python3 tools/bake_exe_patches.py exe_aspect.json src/exe_aspect_patches.h
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
clang --target=x86_64-w64-windows-gnu -std=c11 -nostdlib \
  -mno-stack-arg-probe -Wl,-e,main -DDUMP_BUILD=0 \
  tools/test_exe_patch.c -o "$T/test_exe_patch.exe" -lkernel32
(cd "$T" && WINEDEBUG=-all wine ./test_exe_patch.exe)
echo "c exe patch test ok"
