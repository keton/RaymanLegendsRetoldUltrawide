# Exe aspect patches

The DLL applies the aspect-ratio fix from `source/patchdata.go` **in memory**.
The exe file is not modified, so there is no backup/restore step and no
per-file installer.

## Source of truth

`source/patchdata.go` is the reference. The universal variant is index 5:
it computes `scale = aspect * 9/16`, so 16:9 is a no-op and 32:9 gets the
correct projection.

`src/exe_aspect_patches.h` is generated from that table by:

```
python3 tools/bake_exe_patches.py ../source/patchdata.go src/exe_aspect_patches.h
```

The header stores **file offsets**, exactly as the Go patcher does. The DLL
maps each one through the live PE section table, so the table stays readable
against `patchdata.go` when the game updates.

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
(`file_off_to_rva` in `src/dinput8_proxy.c`) converts the file offsets through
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
(a HUD aspect constant) that are **not** in `patchdata.go`. The DLL treats the
universal sites as already patched and leaves the extra alone. If that extra
becomes required, add it as a separate table entry with its own before/after
and document it here.

Older `patchdata.go` variants (border-only, old-projection, `a`, `b`) are not
targets. An exe in one of those states has neither the original nor the
universal bytes at some sites and is skipped.

## Timing

- `DllMain` applies the table after the log is open and before `load_rules`.
  The image is mapped; the sites are plain code (the on-disk patcher works on
  the same bytes).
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

1. Update `source/patchdata.go` for the new exe first; verify the Go patcher's
   original and universal hashes and that it produces a working exe.
2. Run `python3 tools/bake_exe_patches.py ../source/patchdata.go src/exe_aspect_patches.h`.
3. Verify the table independently: apply variant 5 bytes to the new **original**
   exe at the file offsets and compare the SHA-256 with the Go patcher's
   universal hash. A mismatch means the table or the variant index is wrong.
4. Update the hashes and any site notes in this file.
5. Rebuild; `tools/test_exe_patch.sh` exercises the PE mapping + apply on a
   synthetic image, but it cannot validate new bytes against the real exe.
6. Run the game once and check `exe: aspect ok` and the projection at 32:9.

If the new exe has more/fewer sites, update `NAMES` in
`tools/bake_exe_patches.py` or let it fall back to `site N` names, then update
this table.

## Risks

- A future build may keep the offsets but change the nearby code; the
  preflight catches that (unknown) and leaves the game unpatched.
- If the game verifies its own code pages in memory, in-memory patches could be
  detected. The on-disk Go patcher already works, so the supported build does
  not appear to do that.
- The header contains game code bytes derived from `patchdata.go`. Keep the
  derivation documented; do not hand-edit the arrays.
