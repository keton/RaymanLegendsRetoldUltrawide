// Cinematic aspect state.
#pragma once

#include <atomic>

// The one effective aspect flag the detection logic and F9 both use:
// 1 = forced stock (16:9), 0 = the ultrawide fix.
extern std::atomic<int> g_cinematic_stock_aspect;

// Stateless query for one movie path:
//  1 = force stock aspect, -1 = return to the user's display, 0 = neither.
int cinematic_path_action(const char* path);

// Called from the movie hook for every resolved movie path. Records the
// current movie and its heartbeat; the action is applied when playback ends.
void note_movie_path(const char* path);

// One camera update. Applies the pending action once movie lookups stop, which
// covers natural end, skipping, and the player going away.
void cinematic_frame_tick(void);

// Level identity gates (the overworld asset) checked on every page. A match
// clears the forced stock aspect.
void cinematic_note_level_page(const unsigned char* page, unsigned int len);

// F9: flip the same flag detection uses. Returns the new state.
int cinematic_toggle_stock(void);

// Shutdown diagnostic: total movie lookups observed.
void cinematic_report(void);
