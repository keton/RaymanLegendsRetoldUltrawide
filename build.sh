#!/bin/sh
set -eu
cd "$(dirname "$0")"
cmake --preset linux-mingw
cmake --build --preset linux-mingw
ctest --preset linux-mingw
sha256sum bin/dinput8.dll bin/dinput8_debug.dll bin/rlr_scan.exe
