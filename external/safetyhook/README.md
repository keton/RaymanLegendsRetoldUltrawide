# SafetyHook

Vendored from the v0.7.0 amalgamated release with Zydis:

https://github.com/cursey/safetyhook/releases/download/v0.7.0/safetyhook-amalgamated-zydis.zip

The archive provides `safetyhook.cpp`, `safetyhook.hpp`, `Zydis.c`, and
`Zydis.h`. Do not edit these files except for the local patch below; replace
them from a newer release and keep the upstream license in `LICENSE`.

## Local patch

`safetyhook.cpp` guards its two `#define NOMINMAX` lines with `#ifndef`.
libstdc++'s `os_defines.h` already defines `NOMINMAX` as 1 on mingw, and the
unguarded redefine warns under Clang. `safetyhook.cpp` is also compiled with
`-fno-exceptions` because it reports errors with `std::expected` and never
throws; that keeps Clang from emitting a conflicting `_ZTSSt9exception`
COMDAT against GCC's padded one in `libstdc++.a`. Reapply both changes when
updating the vendored release.
