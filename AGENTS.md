This project is an ultrawide mod for Rayman Legends Retold - game on one of latest iterations of Snowdrop engine

## Project file layout
* `README.md` - document for non technical humans who only want to know how to mod their game for ultrawide. Keep technical project documentation out of there.
* `docs/` - place for technical documentation for developers and AI agents
* `game_data/` - symlink to Steam install of Rayman Legends Retold. Do not assume it's always there. Game data should not be required to build the mod release and are provided as research material only. Optional Golden validation tests may use some of this data but those should be optional since CI won't be provided with any game related material. Be explicit in telling the user about game data nad game asset requirement
* `game_assets/` - symlink to folder containing unpacked .sdfdata archive tree. Like game data this is for reference and research and has to stay on local developer machine. Never assume this folder will be provided. CI won't have it. 

## Rules around game data and assets

Strict 'bring your own game copy' policy.

No game data nor assets should ever be committed in any form. Distributing such material is against the law. If there's any game material available in `./game_data` and `./game_assets` it should stay on this machine. Check repo periodically (during each code review) for violation of this rule. The short patch chunks .rule files use are the closest thing to game material we can ship since without full game they are not useful to anyone.

## Performance is very important

Rayman Legends Retold is heavy on performace despite being 2.5 platformer. It uses advanced lighting and shadow effects based on raytracing.
Because of that we need to evaluate every change with performance impact first approach. Ideally our mod should avoid doing work outside loading screens.

When making a code change and adding periodically running task ask yourself: 
- is this code really necessary as periodic operation
- what is least often it can run
- can we make it do less periodic work 

As a rule of thumb **solutions that need to run every frame are too heavy**. Solutions that periodically call into operating system APIs incur context switch penalty and should met extreme scrutiny.

This mod does 2 high level things 
- modifying assets in RAM during level load using zstd hook. This is complicated - bulk of loading work happens during designated loading screens and fade to black transitions but assets continue to be streamed in the background. Thus zstd hook must say performant or it will introduce random lag spikes and stutters.
- altering game aspect ratio and pillarboxing by hooking camera related functions. This has potential to add work every frame and is performance critical path.

logging should be done in a way that does not cause stutter. For release build of our mod writing log should not block game threads and ideally should happen during initial game boot or shutdown (installing hooks, matching zstd hook rules for the first time). For debug build additional debug logs should keep low performance impact on best effort basis.

checking for game window handle and size should be done sparingly and in light weight fashion. Users set game resolution once and just play their games. Meaning in real session it's unlikely that game windowing mode (borderless/fullscreen/window) will change at all and that screen resolution will change. **Do not check for window size on every frame**.

How game launch looks empirically:
1. steam starts .exe
2. ubisoft save synchronization (ubisoft connect client shim) window appears. Small splash at center of the screen
3. our log goes live so it's plausible DllMain() got executed
4. game window appears

depending on the launch there may be multiple seconds between points 2-4. Do NOT assume timing.

During initial game load (first minute after DllMain() runs) you may opt in for more frequent checks but once game window is found checking should back off to once per 1-2 seconds and be as lightweight as possible.
Avoid scanning all windows on desktop. Scan for all windows per process till you get single window of plausible game size 10 seconds in a row and then back off to checking size of that window. Only if the cached game window is missing scan for others, pick new game window and check its size.

## Lessons learned:
* `README.md` is for non technical human users who just want to install the mod and play their game do not turn it into convenient cave for technical documentation
* all technical information that has to be written down belongs in `docs/`
* do not hard code paths to folders external to this repo. Assume that this project has to build in docker container without any extra files and without game related assets. Python scripts should always ask for a path if they need anything outside this folder. Build scripts may be defaulted to `./game_data` and `./game_assets` but this is allowed only for final golden test that is executed locally on developer machine. The project should build and most tests should run in clean environment that does not have a copy of the game.
* this project supports 32:9 and 21:9 aspect ratios as primary target. Should work on 16:9. But non ultrawide resolution support like 16:10 or 4:3 do not make sense and is out of scope. Our mod is an opt in - user install it to solve lack of 21:9 and wider support.
* `./game_assets` and `./game_data` are symlinks. Standard search tools (`rg`, `fd`, `find`, `grep`) skip symlinks by default and will falsely report that `./game_assets` is empty or missing.
  * Always include a trailing slash (`./game_assets/`) or pass the follow-symlinks flag (`rg -L`, `fd -L`, `find -L`).
  * Never assume assets are missing unless `ls -la ./game_assets/` confirms the target is empty.
* rules in `patches/*.rule` match mostly against assets in 'Phoenix' format (magic starting with `PHX`). 
  
  Some of Phoenix assets are dual format: JSON and binary serialized data. 
  JSON is editor only and can be used by us as an oracle to figure out what asset is. Rules this project uses need to alter binary serialized data part of the asset. 
  
  **Retail game builds (what we have) ignore JSON**. Before working with those assets read `docs/phoenix_format.md` and `docs/rule_workflow.md`.
