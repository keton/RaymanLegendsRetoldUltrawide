#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
MINGW=/usr/x86_64-w64-mingw32
if [ -d "$MINGW/sys-root/mingw/include" ]; then
  MINGW="$MINGW/sys-root/mingw"
fi
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/rules"
printf 'TOKEN\r\nTOKEN\r\n' > "$T/page.json"
cat > "$T/rules/test.rule" <<'EOF'
# test rule: TOKEN -> PATCH
find=VE9LRU4=
replace=UEFUQ0g=
EOF
clang --target=x86_64-w64-windows-gnu -std=c11 -O2 -static-libgcc \
  -I"$MINGW/include" -L"$MINGW/lib" -DDEBUG_BUILD=1 \
  tools/test_c_rule.c -o "$T/test_c_rule.exe"
(cd "$T" && WINEDEBUG=-all wine ./test_c_rule.exe)
echo "c rule test ok"
