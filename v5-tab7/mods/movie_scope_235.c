/* ILCE-6400 FW 2.00 (2019). Extend the stock 2.35:1 movie marker on its
 * existing UI widget. Backup settings and encoder buffers are never written.
 */
#include <stdint.h>

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
typedef struct { float x, y; } Point;
extern void movie_scope_235_original_line(void *, uint32_t, Point, float, float);

typedef struct {
    uint8_t choice, save_failed, pad[2];
    uint32_t verified, active_lines, last_lines, records;
    uint32_t colors[2], draws;
    float bounds[4];
    uint32_t last_context, reported_draw, dirty;
} MovieScopeState;
_Static_assert(sizeof(MovieScopeState) <= 128u, "Movie scope exceeds SMOD bss");
#define ST ((MovieScopeState *)__smod_bss)
#define CFG_PATH "/tmp/a6400-movie-scope.cfg"
#define MASK_COLOR 0xff000000u

static long sc3(long number, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = number;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static int supported_library(const char *path, uint32_t size, uint32_t expected) {
    long fd = sc3(5, (long)path, 0, 0);
    if (fd < 0) return 0;
    int ok = sc3(19, fd, 0, 2) == (long)size && sc3(19, fd, 0, 0) == 0;
    uint8_t data[1024];
    uint32_t hash = 0x811c9dc5u;
    for (uint32_t block = 0; ok && block < 64u; ++block) {
        ok = sc3(3, fd, (long)data, sizeof(data)) == sizeof(data);
        for (uint32_t i = 0; ok && i < sizeof(data); ++i) hash = (hash ^ data[i]) * 0x01000193u;
    }
    sc3(6, fd, 0, 0);
    return ok && hash == expected;
}

static void set_color(uint32_t lines, uint32_t index, uint32_t color) {
    void (*set)(void *, uint32_t, const void *) = (void *)0x0631E055u;
    set((void *)(lines + 0x15cu), index, &color);
}

static void save_status(const uint32_t *status, uint32_t bytes) {
    long fd = sc3(5, (long)"/tmp_bt/mods/movie_scope_235.state", 0x241, 0644);
    if (fd < 0) return;
    for (uint32_t index = 0; index < bytes / 4u; ++index) {
        char text[9];
        for (uint32_t digit = 0; digit < 8u; ++digit) {
            uint32_t value = (status[index] >> (28u - digit * 4u)) & 15u;
            text[digit] = (char)(value < 10u ? '0' + value : 'a' + value - 10u);
        }
        text[8] = '\n';
        sc3(4, fd, (long)text, sizeof(text));
    }
    sc3(6, fd, 0, 0);
}

static uint32_t line_color(uint32_t records, uint32_t index) {
    const uint8_t *color = (const uint8_t *)(records + index * 0x2cu + 0x22u);
    uint32_t value = 0;
    for (uint32_t byte = 0; byte < 4u; ++byte) value |= (uint32_t)color[byte] << (byte * 8u);
    return value;
}

static void restore_colors(uint32_t lines, uint32_t records, uint32_t count) {
    MovieScopeState *state = ST;
    if (!state->dirty) return;
    if (lines == state->last_lines && records == state->records && count == 2u) {
        for (uint32_t index = 0; index < 2u; ++index) {
            if ((state->dirty & (1u << index)) && line_color(records, index) == MASK_COLOR)
                set_color(lines, index, state->colors[index]);
        }
    }
    state->dirty = 0;
}

/* Runs on the stock UI thread after the five marker values have been read.
 * frame belongs to ACT_Marker_BI::update, movie is its native context flag.
 * Only temporary locals are overridden. The original update owns visibility,
 * clipping, LCD/EVF placement, menu transitions and the HUD layer order.
 */
void movie_scope_235_adjust(uint32_t widget, uint8_t *frame, uint32_t movie) {
    MovieScopeState *state = ST;
    state->active_lines = 0;
    if (!state->verified || !widget || widget > 0xffffee50u || !frame) return;
    uint32_t lines = widget + 0xFB8u;
    const uint32_t *object = (const uint32_t *)lines;
    uint32_t records = object[0x1e4u / 4u];
    uint32_t count = ((const uint8_t *)lines)[0x1ecu];
    if (state->last_context != movie + 1u) {
        uint32_t status[8] = {state->choice, state->verified, movie, widget, lines, records, count, state->draws};
        save_status(status, sizeof(status));
        state->last_context = movie + 1u;
    }
    restore_colors(lines, records, count);
    if (state->choice >= 2u || movie != 1u) return;
    frame[0x47] = 1; /* display markers */
    frame[0x45] = 7; /* stock 2.35:1 aspect marker (1.85:1 is option 6) */
    state->active_lines = lines;
}

void movie_scope_235_finished(void) {
    MovieScopeState *state = ST;
    state->active_lines = 0;
    if (state->draws && !state->reported_draw) {
        uint32_t status[12] = {state->choice, state->verified, state->last_lines, state->records,
                               state->colors[0], state->colors[1], state->draws, 0};
        for (uint32_t index = 0; index < 4u; ++index)
            status[index + 8u] = (uint32_t)state->bounds[index];
        save_status(status, sizeof(status));
        state->reported_draw = 1;
    }
}

/* GEN_Lines creates native rectangles. Expand only the two active aspect
 * marker rectangles, retaining the exact stock inner edges and z-order.
 */
void movie_scope_235_line(void *lines, uint32_t index, Point point, float width, float height) {
    MovieScopeState *state = ST;
    if (lines && state->verified && state->choice == 1u && state->active_lines == (uint32_t)lines &&
        index < 2u && ((const uint8_t *)lines)[0x1ecu] == 2u &&
        *(const uint32_t *)((uint32_t)lines + 0x1e4u)) {
        uint32_t records = *(const uint32_t *)((uint32_t)lines + 0x1e4u);
        uint32_t vtable = *(const uint32_t *)lines;
        float (*get_height)(void *) = *(void **)(vtable + 0x28u);
        float canvas_height = get_height(lines);
        if (point.x >= 0 && width > 0 && width <= 4096 && point.y >= 0 && height > 0 &&
            point.y + height <= canvas_height && canvas_height <= 2048) {
            state->bounds[index * 2u] = point.y;
            state->bounds[index * 2u + 1u] = height;
            if (index == 0u) {
                height = point.y + height;
                point.y = 0;
            } else {
                height = canvas_height - point.y;
            }
            if (state->last_lines != (uint32_t)lines || state->records != records) state->dirty = 0;
            state->last_lines = (uint32_t)lines;
            state->records = records;
            if (!(state->dirty & (1u << index))) state->colors[index] = line_color(records, index);
            state->dirty |= 1u << index;
            set_color((uint32_t)lines, index, MASK_COLOR);
            ++state->draws;
        }
    }
    movie_scope_235_original_line(lines, index, point, width, height);
}

static int save_choice(uint8_t choice) {
    uint8_t saved[5] = {'M', 'S', '2', '3', choice};
    long fd = sc3(5, (long)CFG_PATH ".new", 0x241, 0644);
    if (fd < 0) return 0;
    uint32_t used = 0;
    for (uint32_t attempt = 0; used < sizeof(saved) && attempt < 12u; ++attempt) {
        long count = sc3(4, fd, (long)(saved + used), sizeof(saved) - used);
        if (count == -4) continue;
        if (count <= 0 || (uint32_t)count > sizeof(saved) - used) break;
        used += (uint32_t)count;
    }
    return sc3(6, fd, 0, 0) == 0 && used == sizeof(saved) &&
           sc3(38, (long)CFG_PATH ".new", (long)CFG_PATH, 0) == 0;
}

void movie_scope_235_life(int reason) {
    MovieScopeState *state = ST;
    state->active_lines = 0;
    if (reason == 0) state->choice = 2;
    if (reason == 3) {
        state->choice = 2;
        long fd = sc3(5, (long)CFG_PATH, 0, 0);
        if (fd >= 0) {
            uint8_t saved[6];
            if (sc3(3, fd, (long)saved, sizeof(saved)) == 5 && saved[0] == 'M' &&
                saved[1] == 'S' && saved[2] == '2' && saved[3] == '3' && saved[4] <= 2u)
                state->choice = saved[4];
            sc3(6, fd, 0, 0);
        }
    }
    if (reason == 3 || !state->verified)
        state->verified = supported_library("/usr/lib/libObj.so", 20860436u, 0xeb44c6e7u) &&
                          supported_library("/usr/lib/viewUnified2.so", 11530552u, 0xe6bfb74fu);
    if (!state->verified || state->choice > 2u) state->choice = 2;
    state->last_context = 0;
    state->reported_draw = 0;
    state->save_failed = reason != 3 && state->verified && !save_choice(state->choice);
    uint32_t status[4] = {state->choice, state->verified, (uint32_t)reason, state->save_failed};
    save_status(status, sizeof(status));
}
