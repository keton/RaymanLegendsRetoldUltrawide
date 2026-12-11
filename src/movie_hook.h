// Movie-playback hook.
#pragma once

// Install the webm movie-playback hook once; retried from the zstd hook for a
// packer that decrypts code late.
void ensure_movie_hook(void);
