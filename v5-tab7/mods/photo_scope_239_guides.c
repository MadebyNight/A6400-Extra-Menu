/* ACT_IconGridLine is present in the photo view, including with Grid Line OFF.
 * Its parent leaves the display tree for MENU/Fn/playback. Draw on that native
 * UI thread instead of writing a framebuffer from an asynchronous worker.
 */
#include <stdint.h>

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
extern void photo_scope_239_original_grid(void *widget);
extern void photo_scope_239_grid_diagnostic(uint32_t widget, uint32_t appearance);
typedef struct { float x, y; } Point;

typedef struct {
    uint32_t enabled, grid, count, reported;
    uint8_t records[32u * 44u];
} GuideState;

_Static_assert(sizeof(GuideState) + 1024u <= 4096u, "PhotoScope239 masks overlap page buffer");
#ifdef PHOTO_AFTER_COMMIT
_Static_assert(sizeof(GuideState) + 1024u <= 2560u, "PhotoScope239 masks overlap copy state");
#endif
#define GS ((GuideState *)(__smod_bss + 1024u))

static void copy(uint8_t *to, const uint8_t *from, uint32_t bytes) {
    for (uint32_t index = 0; index < bytes; ++index) to[index] = from[index];
}

static void set_count(uint32_t lines, uint32_t count) {
    void (*set)(void *, uint32_t) = (void *)0x0613336Du;
    set((void *)lines, count);
}

static void restore(uint32_t current_grid) {
    GuideState *state = GS;
    if (!state->grid) return;
    uint32_t grid = state->grid, lines = grid + 0x1F0u;
    if (current_grid && current_grid != grid) {
        state->grid = 0;
        return; /* Native view teardown owns the retired widget and its records. */
    }
    state->grid = 0;
    if (state->count) set_count(lines, state->count);
    else {
        /* Sprite allocation requires a positive capacity. Its visible count
         * may be zero; retain storage and hide the appended rectangles.
         */
        void (*visible)(void *, uint32_t) = (void *)0x0631DED5u;
        visible((void *)(lines + 0x15Cu), 0);
        ((uint8_t *)lines)[0x1ECu] = 0;
    }
    uint8_t *records = *(uint8_t **)(lines + 0x1E4u);
    if (records && state->count) copy(records, state->records, state->count * 44u);
}

void photo_scope_239_grid(void *widget) {
    GuideState *state = GS;
    restore((uint32_t)widget + 0x1D8u);
    photo_scope_239_original_grid(widget);
    /* Appearance 1 hides the stock grid. LCD/EVF use the remaining native
     * appearances and publish their own photo viewport below.
     */
    if (!state->enabled || *(const uint32_t *)((uint8_t *)widget + 0x808u) == 1u) return;
    /* Native getMovieModeStatus reads the global movie-mode bit. A photo grid
     * may survive a view transition briefly; never force it visible in video.
     */
    uint32_t (*movie_mode)(void) = (void *)0x1573A2D0u;
    if (movie_mode()) return;
    uint32_t grid = (uint32_t)widget + 0x1D8u, lines = grid + 0x1F0u;
    uint32_t count = ((const uint8_t *)lines)[0x1ECu];
    const uint8_t *records = *(const uint8_t **)(lines + 0x1E4u);
    if (count > 32u || (count && !records)) return;
    const float *extent = (const float *)(grid + 0x1E4u);
    const float *origin = (const float *)(grid + 0x610u);
    float width = extent[0], height = extent[1], x = origin[0], y = origin[1];
    if (!(width >= 160 && width <= 640 && height >= 120 && height <= 480 &&
          x >= 0 && y >= 0 && x + width <= 640 && y + height <= 480)) return;
    /* Native LCD pixels are 4:3; EVF pixels are square in this OSD surface.
     * Accept only observed L photo viewports, including native 16:9. No
     * model setting or guessed aspect enum is needed for a display mask.
     */
    int wide = (width == 640 && height == 480 && x == 0 && y == 0) ||
               (width == 640 && height == 360 && x == 0 && y == 60);
    if (!wide && !((width == 540 && height == 480 && x == 50 && y == 0) ||
                   (width == 640 && height == 428 && x == 0 && y == 26))) return;
    state->count = count;
    if (count) copy(state->records, records, count * 44u);
    set_count(lines, count + 2u);
    if (!*(const uint32_t *)(lines + 0x1E4u) ||
        ((const uint8_t *)lines)[0x1ECu] != count + 2u) return;
    state->grid = grid;
    if (count) copy(*(uint8_t **)(lines + 0x1E4u), state->records, count * 44u);
    /* The user selects the native aspect; we never change camera settings.
     * L JPEG keeps 2512 rows: crop 432/3376 from 16:9, or 744/4000 from 3:2.
     * The native viewport accounts for LCD pixel aspect and EVF placement.
     */
    float fraction = wide ? (432.0f / 3376.0f) : (744.0f / 4000.0f);
    float top = y + height * fraction;
    float bottom = y + height * (1.0f - fraction);
    void (*draw)(void *, uint32_t, Point, float, float) = (void *)0x061331E5u;
    void (*color)(void *, uint32_t, const void *) = (void *)0x0631E055u;
    uint32_t black = 0xFF000000u;
    for (uint32_t index = 0; index < 2u; ++index) {
        Point point = {x, index ? bottom : y};
        draw((void *)lines, count + index, point, width, index ? y + height - bottom : top - y);
        color((void *)(lines + 0x15Cu), count + index, &black);
    }
    void (*display)(void *, int) = (void *)0x157390B4u;
    display((void *)grid, 1);
    if (!state->reported) {
        state->reported = 1;
        photo_scope_239_grid_diagnostic((uint32_t)widget,
                                       *(const uint32_t *)((uint8_t *)widget + 0x808u));
    }
}

void photo_scope_239_guides_enable(int enabled) {
    GuideState *state = GS;
    state->enabled = (uint32_t)enabled;
    if (!enabled) restore(0);
}

void photo_scope_239_grid_destroy(uint32_t widget) {
    if (GS->grid == widget + 0x1D8u) GS->grid = 0;
}
