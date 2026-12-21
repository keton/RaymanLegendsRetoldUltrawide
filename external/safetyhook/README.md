# SafetyHook

Vendored from the v0.8.0 amalgamated release with Zydis:

https://github.com/cursey/safetyhook/releases/download/v0.8.0/safetyhook-amalgamated-zydis.zip

The archive provides `safetyhook.cpp`, `safetyhook.hpp`, `Zydis.c`, and
`Zydis.h`. Do not edit these files; replace them from a newer release and
keep the upstream license in `LICENSE`.

## Local build setting

`safetyhook.cpp` is compiled with `-fno-exceptions` because it reports errors
with `std::expected` and never throws; that keeps Clang from emitting a
conflicting `_ZTSSt9exception` COMDAT against GCC's padded one in
`libstdc++.a`. (The old local patch guarding `#define NOMINMAX` with
`#ifndef` is upstream since v0.8.0.)
