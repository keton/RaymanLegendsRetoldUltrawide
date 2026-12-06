#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python3 tools/bake_exe_patches.py exe_aspect.json src/exe_aspect_patches.h
MINGW=/usr/x86_64-w64-mingw32
if [ -d "$MINGW/sys-root/mingw/include" ]; then
  MINGW="$MINGW/sys-root/mingw"
fi
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
clang --target=x86_64-w64-windows-gnu -std=c11 -O2 -static-libgcc \
  -I"$MINGW/include" -L"$MINGW/lib" -DDEBUG_BUILD=0 \
  tools/test_exe_patch.c -o "$T/test_exe_patch.exe"
(cd "$T" && WINEDEBUG=-all wine ./test_exe_patch.exe)
echo "c exe patch test ok"
