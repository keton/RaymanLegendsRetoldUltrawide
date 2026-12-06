// Process-wide state owned by main.cpp.
#pragma once

// Mapped image base of the game exe. Set once at DLL attach; null before that
// and in processes that are not the game.
char* game_image_base(void);
