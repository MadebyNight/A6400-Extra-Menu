/* LCD composition guides on the stock photo view's actual image rectangle.
 * The VDF grid generator publishes its current viewport even with the grid OFF.
 * Its first vertical and first horizontal records provide y/height and x/width.
 */
#include "photo_scope_239_geometry.h"

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));

#define GUIDE_COLOR 0xFFF8u
#define GUIDE_WIDTH 640u
#define GUIDE_HEIGHT 480u
#define GUIDE_FRAME_BYTES (GUIDE_WIDTH * GUIDE_HEIGHT * 2u)

typedef struct {
    uint32_t physical, mapped;
    uint32_t x, top, bottom, width;
    uint16_t saved[GUIDE_WIDTH * 2u];
} GuideSurface;

typedef struct {
    volatile uint32_t enabled, started;
    GuideSurface surfaces[2];
} GuideState;

_Static_assert(sizeof(GuideState) + 1024u <= 8192u, "PhotoScope239 guides exceed bss");
#define GS ((GuideState *)(__smod_bss + 1024u))

static long syscall3(long number, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = number;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static void *map_physical(long fd, uint32_t address, uint32_t bytes, int writable) {
    register long r0 __asm__("r0") = 0, r1 __asm__("r1") = bytes, r2 __asm__("r2") = writable ? 3 : 1,
                  r3 __asm__("r3") = 1, r4 __asm__("r4") = fd, r5 __asm__("r5") = address >> 12;
    register long r7 __asm__("r7") = 192;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return (uint32_t)r0 >= 0xfffff000u ? (void *)0 : (void *)r0;
}

static int photo_view_active(void) {
    /* The packer relocates this libObj.so text anchor. Keep the following
     * difference arithmetic at runtime because pViewManager is beyond text.
     */
    uint32_t anchor = 0x0655C8F5u; /* ViewManager::getModelInfo */
    __asm__ volatile("" : "+r"(anchor));
    uint32_t *manager = *(uint32_t **)(anchor + 0x01424EACu - 0x008448F5u);
    if (!manager || manager[0] > 100u || !manager[8]) return 0;
    uint32_t *entries = (uint32_t *)manager[8];
    for (uint32_t index = 0; index < manager[0]; ++index) {
        uint32_t *entry = entries + index * 4u;
        if (entry[2] == manager[23] && entry[1]) {
            return *(uint32_t *)entry[1] == 0x15EC4D90u; /* ViewStlrec vtable */
        }
    }
    return 0;
}

static void restore_surface(GuideSurface *surface) {
    if (!surface->mapped || !surface->width) return;
    volatile uint16_t *pixels = (volatile uint16_t *)surface->mapped;
    for (uint32_t line = 0; line < 2u; ++line) {
        uint32_t y = line ? surface->bottom : surface->top;
        for (uint32_t x = 0; x < surface->width; ++x) {
            volatile uint16_t *pixel = pixels + y * GUIDE_WIDTH + surface->x + x;
            if (*pixel == GUIDE_COLOR) *pixel = surface->saved[line * GUIDE_WIDTH + x];
        }
    }
    surface->width = 0;
}

static void *guide_worker(void *unused) {
    (void)unused;
    GuideState *state = GS;
    long fd = syscall3(5, (long)"/dev/mem", 2, 0);
    volatile uint32_t *vph = fd < 0 ? 0 : map_physical(fd, 0xF3440000u, 8192u, 0);
    volatile uint32_t *grid_page = fd < 0 ? 0 : map_physical(fd, 0x041C2000u, 4096u, 0);
    if (!vph || !grid_page) {
        if (vph) syscall3(91, (long)vph, 8192, 0);
        if (grid_page) syscall3(91, (long)grid_page, 4096, 0);
        if (fd >= 0) syscall3(6, fd, 0, 0);
        state->started = 0;
        return 0;
    }
    const volatile uint32_t *grid = grid_page + (0xDC8u + 0x48u) / 4u;
    for (;;) {
        uint32_t x = grid[8], y = grid[1], width = grid[10], height = grid[2];
        int evf = width > GUIDE_WIDTH && width <= 1024u && x <= 1024u - width &&
                  height <= 768u && y <= 768u - height;
        uint32_t coordinate_width = evf ? 1024u : GUIDE_WIDTH;
        uint32_t coordinate_height = evf ? 768u : GUIDE_HEIGHT;
        uint32_t physical = vph[0x1320u / 4u];
        int active = state->enabled && photo_view_active() && (vph[0x1300u / 4u] & 2u) &&
                     vph[0x1324u / 4u] == GUIDE_WIDTH * 2u &&
                     vph[0x132Cu / 4u] + 1u == GUIDE_HEIGHT &&
                     ((vph[0x1348u / 4u] & 65535u) == 0u ||
                      (vph[0x1348u / 4u] & 65535u) == GUIDE_WIDTH * 2u) &&
                     !(vph[0x404u / 4u] & 1u) &&
                     width >= 160u && width <= coordinate_width && x <= coordinate_width - width &&
                     height >= 120u && height <= coordinate_height && y <= coordinate_height - height &&
                     physical >= 0x20000000u && physical <= 0x40000000u - GUIDE_FRAME_BYTES &&
                     !(physical & 4095u);
        /* VDF's panel canvas uses the LCD's 4:3 pixel aspect ratio. Scale the
         * retained vertical fraction, preserving the original image placement.
         */
        PhotoScope239Rect crop;
        PhotoScope239Alignment alignment = {1, 1, 1, 1};
        if (active) active = photo_scope_239_crop(width * (evf ? 1u : 4u),
                                                   height * (evf ? 1u : 3u), &alignment, &crop);
        uint32_t top = active ? y + (evf ? crop.y : crop.y / 3u) : 0;
        uint32_t bottom = active ? y + (evf ? crop.y + crop.height : (crop.y + crop.height) / 3u) : 0;
        if (evf) {
            x = x * 5u >> 3u;
            width = width * 5u >> 3u;
            top = top * 5u >> 3u;
            bottom = bottom * 5u >> 3u;
        }
        for (uint32_t index = 0; index < 2u; ++index) {
            GuideSurface *surface = &state->surfaces[index];
            if (!active || surface->x != x || surface->top != top || surface->bottom != bottom ||
                surface->width != width) restore_surface(surface);
        }
        if (active && bottom < GUIDE_HEIGHT) {
            GuideSurface *surface = state->surfaces;
            if (surface->physical != physical && surface->mapped) ++surface;
            if (surface->physical != physical) {
                restore_surface(surface);
                if (surface->mapped) syscall3(91, surface->mapped, GUIDE_FRAME_BYTES, 0);
                surface->physical = physical;
                surface->mapped = (uint32_t)map_physical(fd, physical, GUIDE_FRAME_BYTES, 1);
            }
            if (surface->mapped) {
                int first = surface->width == 0;
                volatile uint16_t *pixels = (volatile uint16_t *)surface->mapped;
                for (uint32_t line = 0; line < 2u; ++line) {
                    uint32_t line_y = line ? bottom : top;
                    for (uint32_t column = 0; column < width; ++column) {
                        volatile uint16_t *pixel = pixels + line_y * GUIDE_WIDTH + x + column;
                        if (first || *pixel != GUIDE_COLOR) surface->saved[line * GUIDE_WIDTH + column] = *pixel;
                        *pixel = GUIDE_COLOR;
                    }
                }
                surface->x = x;
                surface->top = top;
                surface->bottom = bottom;
                surface->width = width;
            }
        }
        uint32_t delay[2] = {0, 20000000u};
        syscall3(162, (long)delay, 0, 0);
    }
}

void photo_scope_239_guides_enable(int enabled) {
    GS->enabled = (uint32_t)enabled;
    if (!enabled || !__sync_bool_compare_and_swap(&GS->started, 0u, 1u)) return;
    uint32_t thread = 0;
    int (*create)(uint32_t *, void *, void *(*)(void *), void *) = (void *)0x05E19260u;
    int (*detach)(uint32_t) = (void *)0x05E16CF4u;
    if (create(&thread, 0, guide_worker, 0) == 0) detach(thread);
    else GS->started = 0;
}
