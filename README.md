# Rayman Legends Retold ultrawide fix

A small mod that makes Rayman Legends Retold fill an ultrawide screen correctly. It fixes the game's aspect ratio and keeps various UI elements at their intended size on ultrawide displays.

The mod is a single file, `dinput8.dll`, placed next to the game executable. It does not modify the game's files or saves. Delete the DLL to remove it.

## Requirements

You need Rayman Legends Retold on Steam (latest build), Windows or Linux through Proton.

The mod checks the game executable when it loads, so a future game update may need a new release. Check the [Releases page](https://github.com/keton/RaymanLegendsRetoldUltrawide/releases) if the mod stops working after an update.

## Install

1. Close the game.
2. Open the [latest release](https://github.com/keton/RaymanLegendsRetoldUltrawide/releases/latest) and download the zip file.
3. Extract the zip.
4. In Steam, right-click Rayman Legends Retold and choose **Manage > Browse local files**.
5. Copy `dinput8.dll` from the extracted release into the folder that opens. It must sit next to `RaymanLegendsRetold_steam.exe`.
6. Start the game.

The release zip also contains `dinput8_debug.dll` and a `patches` folder. You do not need them for normal play; they are for troubleshooting and development.

## If something does not work

- The game looks unchanged: check that `dinput8.dll` is directly in the folder with `RaymanLegendsRetold_steam.exe`, not in a subfolder.
- The game does not start: remove `dinput8.dll` and try again. If the game starts without it, another DLL mod may conflict.
- The mod stopped working after a game update: this release targets the latest game build when it was made. Look for a newer release.
- For help, include `dinput8_log.txt` from the game folder.

## About this project

This project was reverse engineered and coded with AI assistance. The findings about the game's formats and what to patch came from the project author. Play tested on the latest game update under Linux/Proton.

Technical documentation, build instructions, and the rule workflow are in [`docs/`](docs/).
