#!/bin/sh
set -eu
cd "$(dirname "$0")"
mkdir -p bin
python3 tools/bake_rules.py rules src/rules_baked.h
python3 tools/bake_exe_patches.py exe_aspect.json src/exe_aspect_patches.h
APP_VERSION="${APP_VERSION:-1.0}"
MINGW_LIB=/usr/x86_64-w64-mingw32/lib
if [ -e /usr/x86_64-w64-mingw32/sys-root/mingw/lib/libkernel32.a ]; then
  MINGW_LIB=/usr/x86_64-w64-mingw32/sys-root/mingw/lib
fi
build() {
  clang --target=x86_64-w64-windows-gnu -shared -nostdlib -O2 \
    -fno-stack-protector -fno-builtin -mno-stack-arg-probe \
    -Wl,--entry,DllMain -Isrc \
    -DDEBUG_BUILD="$1" -DAPP_VERSION="\"$APP_VERSION\"" \
    -o "$2" src/dinput8_proxy.c \
    -L"$MINGW_LIB" -lkernel32
}
build 0 bin/dinput8.dll
build 1 bin/dinput8_debug.dll
sha256sum bin/dinput8.dll bin/dinput8_debug.dll
python3 tools/test_rule_synthetic.py
python3 tools/test_phoenix_synthetic.py
tools/test_c_rule.sh
tools/test_exe_patch.sh
