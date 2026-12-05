This project is an ultrawide mod for Rayman Legends Retold - game on one of latest iterations of Snowdrop engine

## Project layout
* `README.md` - document for non technical humans who only want to know how to mod their game for ultrawide. Keep technical project documentation out of there.
* `docs/` - place for technical documentation for developers and AI agents
* `game_data/` - symlink to Steam install of Rayman Legends Retold. Do not assume it's always there. Game data should not be required to build the mod release and are provided as research material only. Optional Golden validation tests may use some of this data but those should be optional since CI won't be provided with any game related material. Be explicit in telling the user about game data nad game asset requirement
* `game_assets/` - symlink to folder containing unpacked .sdfdata archive tree. Like game data this is for reference and research and has to stay on local developer machine. Never assume this folder will be provided. CI won't have it. 

## Rules around game data and assets

Strict 'bring your own game copy' policy.

No game data nor assets should ever be committed in any form. Distributing such material is against the law. If there's any game material available in `./game_data` and `./game_assets` it should stay on this machine. Check repo periodically (during each code review) for violation of this rule. The short patch chunks .rule files use are the closest thing to game material we can ship since without full game they are not useful to anyone.

## Lessons learned:
* `README.md` is for non technical human users who just want to install the mod and play their game do not turn it into convenient cave for techniacl documentation
* all technical information that has to be written down belongs in `docs/`
* do not hard code paths to folders external to this repo. Assume that this project has to build in docker container without any extra files and without game related assets. Python scripts should always ask for a path if they need anything outside this folder. Build scripts may be defaulted to `./game_data` and `./game_assets` but this is allowed only for final golden test that is executed locally on developer machine. The project should build and most tests should run in clean environment that does not have a copy of the game.