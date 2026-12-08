# Diagnostic scanner

`rlr_scan.exe` is a read-only support tool. It scans the game executables in a
folder and writes a text report that lets us tell whether the hook patterns
still match on another build or store variant. It never modifies the game, the
exe, or the mod, and it does not run the game.

The mod itself is unchanged by the scan. The scanner shares only the signature
catalog with the DLL: `src/pattern_sites.h`. Its PE reader, matcher, report
writer, and CLI live under `tools/scan/`.

## Use

1. Copy `rlr_scan.exe` next to the game `.exe`.
2. Run it. With no arguments it scans its own folder, including two levels of
   subfolders, and writes `rlr_scan_report.txt` next to itself.
3. Send that report. Do not send the game executable.

Double-clicking works: the console waits for Enter after the scan. A command
prompt can be used as well:

```
rlr_scan.exe [folder-or-exe] [--out report.txt]
```

If the game folder is not writable (for example under `Program Files`), the
report is written to the Desktop or `%TEMP%` and the console prints the path.

The scanner skips itself, symlinks, and non-`.exe` files. It scans up to two
subfolder levels so Ubisoft-style layouts with the game below the install root
still work.

## Report

The report is plain UTF-8 text, capped at 256 KiB. It contains:

- build identity: file name relative to the scanned folder, size, SHA-256, PE
  machine/bitness, timestamp, checksum, image base/size, and the file version
  resource strings;
- section inventory with virtual/raw sizes, access flags, and sampled Shannon
  entropy (a packing hint);
- plaintext hint counts for `Snowdrop`, `Rayman Legends`,
  `RaymanLegendsRetold`, `UPC_`, `UbisoftConnect`, `Steam64`, and `uplay`;
- one record per signature: the four aspect sites plus the zstd entry. A match
  records its RVA, section, and a bounded byte window around it. A miss records
  exact-run anchors derived from the same pattern, candidate RVAs, and byte
  windows so a new pattern can be authored from the report alone.

`verdict GAME` means a signature matched. `GAME-CANDIDATE` means the file looks
like the game (Snowdrop/Ubisoft section names, Rayman version strings, or hint
strings) but no signature matched; that is the interesting non-Steam case.
`OTHER` files are listed with identity only, to keep the report readable.

## Limitations

- The scan is on-disk. If the engine code is encrypted or packed on disk, no
  pattern can match; the section names and entropy in the report show that.
  The next step in that case is a debug-DLL scan of the mapped image, not a
  different scanner pattern.
- Matches are searched in executable sections; if a build moves hook code into
  a non-executable section the report will say no match even though the bytes
  exist.
- Byte windows are bounded code excerpts. They are not the executable, but do
  not commit a report into the repository.

## Build and test

`rlr_scan` is built by the normal CMake build and lands in `bin/`. It needs no
game data at build time. CI uploads it with the release artifacts but does not
put it inside the mod zip.

`ctest -R scan` runs a synthetic-PE unit test with no game material. The
existing `aspect_signature` and `zstd_signature` checks read the same shared
header on a developer machine that has `./game_data`.
