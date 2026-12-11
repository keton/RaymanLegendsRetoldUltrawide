// Cinematic aspect state.
//
// Two independent movie sets:
//   - a movie in k_stock_movies forces stock (16:9) aspect when its playback
//     ends (natural end or skip), and stays in effect;
//   - a movie in k_wide_movies clears it when its playback ends, returning to
//     the user's display aspect.
// Add a marker to either set when another level needs the workaround.
//
// Playback end is detected by the movie lookup heartbeat: the UI movie nodes
// resolve their path every update frame while the player is alive. A pause in
// that heartbeat means the player ended or went away, which is also what a
// skip does.
#include "cinematic_watch.h"
#include "utils.h"
#include <string.h>

std::atomic<int> g_cinematic_stock_aspect{0};

struct CinematicMarker {
    const char* marker;  // case-insensitive movie path substring
    const char* label;   // log label
};

// Match the stable cinematic numbers, not the names: game data spells
// "grundemord"/"grundermord" inconsistently, and these numbers are unique in
// movie paths.
static const CinematicMarker k_stock_movies[] = {
    // tnt9 "Breathing Fire": Grundermord boss intro.
    { "cin0060", "tnt9 boss intro" },
};

static const CinematicMarker k_wide_movies[] = {
    // tnt9 "Breathing Fire": Grundermord boss outro.
    { "cin0070", "tnt9 boss outro" },
};

#define STOCK_COUNT ((int)(sizeof(k_stock_movies) / sizeof(k_stock_movies[0])))
#define WIDE_COUNT ((int)(sizeof(k_wide_movies) / sizeof(k_wide_movies[0])))

// Decompressed pages that mean "back in an overworld". One row per kingdom;
// add a row with the level's page identity when another boss needs it.
struct LevelGate {
    unsigned int len;
    unsigned int off;
    const char* marker;
    const char* label;
};

static const LevelGate k_overworld_gates[] = {
    // PHW_HUD_LumsCounterSubhub: the subhub lums wallet, loaded when an
    // overworld is active. The subhub asset is shared by all kingdoms.
    { 12474, 11908,
      "\x70\x6b\x45\x4b\x55\x92\xd5\x4d\x82\xfd\xfa\xd2\x3c\x74\x30\x94",
      "subhub lums counter (overworld)" },
    // hub_01_tnt_teensiesintrouble.levelshub, "Old Teensie Kingdom". Match the
    // internal level id, not the localized display name.
    { 14706, 93, "Hub_01_TNT_Teens", "old teensie kingdom overworld" },
};

#define GATE_COUNT ((int)(sizeof(k_overworld_gates) / sizeof(k_overworld_gates[0])))

// A movie lookup gap this long means the player is gone. The nodes resolve
// their path every frame, so this only elapses after end/skip/teardown.
#define MOVIE_END_GAP_MS 250

static const CinematicMarker* match_marker(const char* path,
                                           const CinematicMarker* markers, int count) {
    for (int i = 0; i < count; i++) {
        if (str_contains_ci(path, markers[i].marker)) return &markers[i];
    }
    return 0;
}

int cinematic_path_action(const char* path) {
    if (!path) return 0;
    // A path that matched both sets is a data error; prefer restoring the
    // user's display over forcing 16:9 on a movie that was not meant to.
    if (match_marker(path, k_wide_movies, WIDE_COUNT)) return -1;
    if (match_marker(path, k_stock_movies, STOCK_COUNT)) return 1;
    return 0;
}

#define MOVIE_SEEN_MAX 8
// Diagnostic-only path log. Movie updates may run on more than one thread, so
// the list is atomic and the count is clamped at read time.
static std::atomic<unsigned long long> g_movie_seen[MOVIE_SEEN_MAX]{};
static std::atomic<int> g_movie_seen_count{0};

// Pending movie state, written by the UI thread and consumed by the render
// thread's watchdog.
static std::atomic<unsigned long long> g_pending_hash{0};
static std::atomic<const CinematicMarker*> g_pending_marker{0};
static std::atomic<int> g_pending_action{0};
static std::atomic<int> g_pending_armed{0};
static std::atomic<int> g_pending_calls{0};
static std::atomic<unsigned long long> g_pending_tick{0};
static std::atomic<int> g_pending_live{0};
static std::atomic<unsigned long long> g_movie_lookups{0};

static void log_movie_path(const char* path) {
    char line[200]; char* out = line;
    out = append_str(out, "movie: playing ");
    int room = (int)(line + sizeof line - 3 - out);
    int len = 0;
    while (path[len] && len < room) len++;
    for (int i = 0; i < len; i++) out[i] = path[i];
    out += len;
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

static void log_action(const char* what, const CinematicMarker* marker) {
    char line[160]; char* out = line;
    out = append_str(out, "aspect fix: ");
    out = append_str(out, what);
    if (marker) {
        out = append_str(out, ": ");
        out = append_str(out, marker->label);
    }
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}

static void clear_pending(void) {
    g_pending_live.store(0, std::memory_order_relaxed);
    g_pending_hash.store(0, std::memory_order_relaxed);
    g_pending_action.store(0, std::memory_order_relaxed);
    g_pending_marker.store(0, std::memory_order_relaxed);
    g_pending_armed.store(0, std::memory_order_relaxed);
}

static void clear_stock(const char* why) {
    clear_pending();
    if (g_cinematic_stock_aspect.exchange(0, std::memory_order_relaxed))
        log_action(why, 0);
}

void note_movie_path(const char* path) {
    if (!path || !path[0]) return;
    unsigned long long hash = fnv1a64(path, (unsigned int)strlen(path));
    g_movie_lookups.fetch_add(1, std::memory_order_relaxed);

    int seen_count = g_movie_seen_count.load(std::memory_order_relaxed);
    if (seen_count > MOVIE_SEEN_MAX) seen_count = MOVIE_SEEN_MAX;
    int seen = 0;
    for (int i = 0; i < seen_count; i++) {
        if (g_movie_seen[i].load(std::memory_order_relaxed) == hash) { seen = 1; break; }
    }
    if (!seen) {
        if (g_movie_seen_count.load(std::memory_order_relaxed) < MOVIE_SEEN_MAX) {
            int index = g_movie_seen_count.fetch_add(1, std::memory_order_relaxed);
            if (index >= 0 && index < MOVIE_SEEN_MAX)
                g_movie_seen[index].store(hash, std::memory_order_relaxed);
        }
        log_movie_path(path);
    }

    // A different movie starts a new pending action and needs two heartbeats
    // before the watchdog trusts the gap.
    if (g_pending_hash.load(std::memory_order_relaxed) != hash) {
        g_pending_hash.store(hash, std::memory_order_relaxed);
        int action = cinematic_path_action(path);
        const CinematicMarker* marker = match_marker(path, k_wide_movies, WIDE_COUNT);
        if (!marker) marker = match_marker(path, k_stock_movies, STOCK_COUNT);
        // A wide movie must play wide: return to the user's display as soon as
        // it starts, not after it ends.
        if (action < 0) {
            action = 0;
            if (g_cinematic_stock_aspect.exchange(0, std::memory_order_relaxed))
                log_action("wide aspect at playback start", marker);
            marker = 0;
        }
        g_pending_action.store(action, std::memory_order_relaxed);
        g_pending_marker.store(marker, std::memory_order_relaxed);
        g_pending_calls.store(1, std::memory_order_relaxed);
        g_pending_armed.store(0, std::memory_order_relaxed);
    } else if (g_pending_calls.fetch_add(1, std::memory_order_relaxed) >= 1) {
        g_pending_armed.store(1, std::memory_order_relaxed);
    }
    g_pending_tick.store(GetTickCount64(), std::memory_order_relaxed);
    g_pending_live.store(1, std::memory_order_relaxed);
}

void cinematic_frame_tick(void) {
    if (!g_pending_live.load(std::memory_order_relaxed)) return;
    if (!g_pending_armed.load(std::memory_order_relaxed)) return;
    unsigned long long now = GetTickCount64();
    unsigned long long last = g_pending_tick.load(std::memory_order_relaxed);
    if (now - last < MOVIE_END_GAP_MS) return;

    // Playback ended or was skipped: apply the action once.
    const CinematicMarker* marker = g_pending_marker.load(std::memory_order_relaxed);
    int action = g_pending_action.load(std::memory_order_relaxed);
    clear_pending();
    if (action > 0) {
        if (!g_cinematic_stock_aspect.exchange(1, std::memory_order_relaxed))
            log_action("stock aspect forced at playback end", marker);
    } else if (action < 0) {
        if (g_cinematic_stock_aspect.exchange(0, std::memory_order_relaxed))
            log_action("forced stock aspect cleared at playback end", marker);
    }
}

void cinematic_note_level_page(const unsigned char* page, unsigned int len) {
    if (!page) return;
    for (int i = 0; i < GATE_COUNT; i++) {
        const LevelGate* gate = &k_overworld_gates[i];
        if (len != gate->len || gate->off + 16 > len) continue;
        if (memcmp(page + gate->off, gate->marker, 16)) continue;
        clear_stock("forced stock aspect cleared by overworld asset");
        return;
    }
}

int cinematic_toggle_stock(void) {
    // Atomic flip: detection can write concurrently.
    int previous = g_cinematic_stock_aspect.fetch_xor(1, std::memory_order_relaxed);
    return previous ^ 1;
}

void cinematic_report(void) {
    char line[96]; char* out = line;
    out = append_str(out, "movie: lookups ");
    out = append_dec(out, g_movie_lookups.load(std::memory_order_relaxed));
    *out++ = '\r'; *out++ = '\n';
    write_log(line, (DWORD)(out - line));
}
