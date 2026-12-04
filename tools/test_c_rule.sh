#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/dinput8_patches/rules"
printf 'TOKEN\r\nTOKEN\r\n' > "$T/page.json"
cat > "$T/dinput8_patches/rules/test.rule" <<'EOF'
# test rule: TOKEN -> PATCH
find=VE9LRU4=
replace=UEFUQ0g=
EOF
clang --target=x86_64-w64-windows-gnu -std=c11 -nostdlib \
  -mno-stack-arg-probe -Wl,-e,main -DDUMP_BUILD=1 \
  tools/test_c_rule.c -o "$T/test_c_rule.exe" -lkernel32
(cd "$T" && WINEDEBUG=-all wine ./test_c_rule.exe)
echo "c rule test ok"
