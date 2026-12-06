# Exe aspect patches

The DLL applies the universal aspect-ratio fix in memory. The exe file is not
modified, so there is no backup/restore step and no per-file installer.

## Standalone table

`patches/exe_aspect.json` in this repo is the source of truth:

- exe name and variant description;
- original and universal SHA-256 values;
- five sites: file offset, short name, role, before bytes, after bytes;
- notes about the local `hudcanvas` variant.

`exe_aspect_patches.h` is generated into `build/linux-mingw/generated/` from that JSON by
`tools/bake_exe_patches.py`. CMake regenerates it when the JSON changes.
Do not edit the generated header.

The bytes were originally recovered in the separate Go aspect patcher. This
repo now carries the standalone record; no external checkout is required.

## Table

| file offset | bytes | role |
|---|---|---|
| `0x1BBE753` | 8 | call into the projection cave |
| `0x1BBEDD0` | 12 | call into the scale cave |
| `0x4556AEB` | 2 | conditional jump on the border/projection path |
| `0x4938690` | 41 | code cave: projection/aspect gate (`0xCC` padding) |
| `0x495B2D0` | 45 | code cave: `scale = aspect * 9/16` (`0xCC` padding) |

The cave bytes use relative calls and RIP-relative constants, so the patches
are position-independent and survive ASLR. The PE mapper
(`file_offset_to_rva` in `src/dinput8_proxy.cpp`) converts the file offsets through
the section table; nothing assumes the `.tls` delta.

## States and gating

`apply_exe_patches` preflights every site before writing:

- every site already equals the target (universal) → `exe: aspect already patched`, no write;
- every site is either original or target → write the original ones;
- any site is neither → `exe: aspect skipped (unknown build)`, no write.

The preflight prevents a partially patched image. Known builds:

| exe | sha256 | state |
|---|---|---|
| original | `b06e8be021b15354d59952db392f4087847a4cd03ddc22d463223acff4a2472d` | original bytes |
| universal | `26f878e7316690d8fa8ba40607cf2c000d80164c248ed816269933b0b279c82a` | target bytes |
| local hudcanvas | `10b05df55cb69d2fa714276f77491ec791494a799104c23fab038b88327e25c7` | universal + extra HUD constant |

The local `hudcanvas` exe has four extra bytes at `0x32DB7A1` / `0x32DB7AE`
(a HUD aspect constant) that are **not** in `patches/exe_aspect.json`. The DLL treats
the universal sites as already patched and leaves the extra alone. If that
extra becomes required, add it as a separate site in the JSON with its own
before/after and document it here.

Older variants of the original patcher (border-only, old-projection, `a`, `b`)
are not targets. An exe in one of those states has neither the original nor
the universal bytes at some sites and is skipped.

## Timing

- `DllMain` applies the table after the log is open and before `load_rules`.
  The image is mapped; the sites are plain code.
- The first zstd decompression retries once if the first attempt failed. This
  covers a packer/VMProtect stub that decrypts or copies the code after
  `DllMain`. The retry is serialized by `g_exe_lock`.
- After two failed attempts the DLL stops trying; the game runs unpatched and
  the log says so.

Log lines:

```
exe: aspect ok
exe: aspect already patched
exe: aspect skipped (unknown build)
exe: aspect skipped (protect)
```

The debug build also logs one line per site:

```
exe site projection call off=1bbe753 rva=1bbf153 before
...
```

## Updating for a new game build

1. Edit `patches/exe_aspect.json`: offsets, before/after bytes, hashes, notes.
2. Run `./build.sh`. It regenerates `build/linux-mingw/generated/exe_aspect_patches.h`, builds both
   DLLs, and runs the tests.
3. Verify the table independently: apply the JSON `after` bytes to the new
   **original** exe at the JSON file offsets and compare the SHA-256 with
   `hashes.universal`. A mismatch means the table is wrong.
4. Update the hashes and any site notes in this file.
5. Run the game once and check `exe: aspect ok` and the projection at 32:9.

The `exe_patch` CTest exercises the PE mapping and apply logic on a
synthetic image, but it cannot validate new bytes against the real exe; step 3
is the data check.

## Risks

- A future build may keep the offsets but change the nearby code; the
  preflight catches that (unknown) and leaves the game unpatched.
- If the game verifies its own code pages in memory, in-memory patches could be
  detected. The on-disk patcher already works, so the supported build does not
  appear to do that.
- The JSON contains game code bytes. Keep the derivation documented; edit the
  JSON, not the generated header.
