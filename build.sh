#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p bin
python3 tools/bake_rules.py rules src/rules_baked.h
python3 tools/bake_exe_patches.py exe_aspect.json src/exe_aspect_patches.h
build() {
  clang --target=x86_64-w64-windows-gnu -shared -nostdlib -O2 \
    -fno-stack-protector -fno-builtin -Wl,--entry,DllMain -Isrc \
    -DDUMP_BUILD="$1" -o "$2" src/dinput8_proxy.c \
    -L/usr/x86_64-w64-mingw32/sys-root/mingw/lib -lkernel32
}
build 0 bin/dinput8.dll
build 1 bin/dinput8_debug.dll
sha256sum bin/dinput8.dll bin/dinput8_debug.dll
tools/test_c_rule.sh
tools/test_exe_patch.sh
