#ifndef PHOTO_SCOPE_239_VIEWER_H
#define PHOTO_SCOPE_239_VIEWER_H

extern uint32_t photo_scope_239_preview_bytes(void);
extern int photo_scope_239_preview(void *, uint32_t, uint32_t, int (*)(void *, uint8_t *, uint32_t),
                                   int (*)(void *, uint32_t, const uint16_t *), void *);

enum { VIEW_IDLE, VIEW_PENDING, VIEW_READING, VIEW_READY, VIEW_FAILED, VIEW_CANCELLED, VIEW_WAITING };
enum { VIEW_WIDTH = 188, VIEW_HEIGHT = 79, VIEW_BYTES = 32768 };
enum { VIEW_SCAN_ERROR = 15, VIEW_CHANGED = 16, VIEW_STALE = 17 };

typedef struct {
    uint32_t generation, size, checksum;
    char path[34];
} ScopeRecent;

typedef struct {
    uint32_t state, generation, menu, language, thread, timer, ticks, shown, constructed, error;
    uint32_t image[2], icon[136];
    uint16_t *pixels;
    char previous[34], selected[34];
} ScopeViewer;

#define VIEWER ((ScopeViewer *)(__smod_bss + 2688u))
#define SCOPE_OBJ(offset) ((void *)(0x05d18001u + (offset)))
_Static_assert(sizeof(ScopeViewer) <= 4096u - 2688u, "Photo album state overflow");
_Static_assert(VIEW_WIDTH * VIEW_HEIGHT * 2u <= VIEW_BYTES, "Photo album bitmap overflow");

static int scope_view_active(uint32_t generation) {
    return __atomic_load_n(&VIEWER->state, __ATOMIC_ACQUIRE) == VIEW_READING && scope_allowed(generation);
}

#define scope_allowed scope_view_active
#include "photo_scope_239_album.h"
#undef scope_allowed

static int scope_view_read(void *context, uint8_t *data, uint32_t length) {
    ScopeIo *io = context;
    if (!scope_view_active(io->generation)) return -1;
    int count = scope_read(io, data, length);
    if (count > 0) io->checksum = scope_checksum(io->checksum, data, (uint32_t)count);
    return count;
}

static int scope_view_row(void *context, uint32_t line, const uint16_t *row) {
    ScopeIo *io = context;
    if (line >= 157u || !scope_view_active(io->generation)) return 0;
    if (!(line & 1u)) {
        uint16_t *target = VIEWER->pixels + (line >> 1) * VIEW_WIDTH;
        for (uint32_t column = 0; column < VIEW_WIDTH; ++column) target[column] = row[column * 2u];
    }
    return 1;
}

static int scope_view_decode(ScopeViewer *viewer, uint8_t *scratch, const ScopeRecent *recent) {
    uint32_t generation = viewer->generation, size = 0;
    if (!scope_view_active(generation)) return VIEW_STALE;
    int current = recent->size && recent->generation == generation;
    if (current && !scope_album_path(recent->path)) return VIEW_CHANGED;
    if (current && !viewer->previous[0]) {
        copy_bytes((uint8_t *)viewer->selected, (const uint8_t *)recent->path, sizeof(recent->path));
        if (viewer->shown < 32u) log_event("view-recent\n", 12);
    } else {
        uint32_t volume = __atomic_load_n(&SCOPE_GATE->history_volume, __ATOMIC_ACQUIRE);
        int result = scope_album_select(viewer->selected, current ? recent->path[0] : (volume & 1u ? 'B' : 'A'),
                                        viewer->previous[0] ? viewer->previous : 0, scratch, SCOPE_CAPACITY, generation);
        if (result == SCOPE_ALBUM_CANCELLED) return VIEW_STALE;
        if (result == SCOPE_ALBUM_EMPTY) return current ? VIEW_CHANGED : 1;
        if (result != SCOPE_ALBUM_FOUND) return VIEW_SCAN_ERROR;
    }
    int verify = current && scope_equal(viewer->selected, recent->path, 33u);
    if (!scope_view_active(generation)) return VIEW_STALE;
    if (scope_size(viewer->selected, &size) || !size) return 2;
    if (verify && size != recent->size) return VIEW_CHANGED;
    if (capture_free_kib() < NORMAL_LOW_KIB + (VIEW_BYTES * 2u + SCOPE_NATIVE_MARGIN) / 1024u) return 3;
    viewer->pixels = allocate(0, VIEW_BYTES);
    if (!viewer->pixels) return 3;
    ScopeIo io;
    io.generation = generation;
    io.checksum = ~0u;
    io.read_bytes = 0;
    if (!scope_view_active(generation) || scope_fs_open(viewer->selected, &io.input, 1u)) return 4;
    int result = photo_scope_239_preview(scratch, SCOPE_CAPACITY, size, scope_view_read, scope_view_row, &io);
    if (scope_fs_close(io.input) || result != 1 || io.read_bytes != size) return 5;
    if (!scope_view_active(generation)) return VIEW_STALE;
    if (verify && io.checksum != recent->checksum) return VIEW_CHANGED;
    if (viewer->shown < 32u) {
        log_event("view-crc\n", 9);
        log_number(~io.checksum);
    }
    return 0;
}

static void scope_view_release(ScopeViewer *viewer) {
    if (viewer->pixels) syscall3(91, (long)viewer->pixels, VIEW_BYTES, 0);
    viewer->pixels = 0;
}

static void scope_view_work(uint8_t *scratch, const ScopeRecent *recent) {
    ScopeViewer *viewer = VIEWER;
    uint32_t expected = VIEW_PENDING;
    if (!__atomic_compare_exchange_n(&viewer->state, &expected, VIEW_READING, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;
    viewer->error = scope_view_decode(viewer, scratch, recent);
    expected = VIEW_READING;
    if (!__atomic_compare_exchange_n(&viewer->state, &expected, viewer->error ? VIEW_FAILED : VIEW_READY,
                                     0, __ATOMIC_RELEASE, __ATOMIC_RELAXED)) {
        scope_view_release(viewer);
        __atomic_store_n(&viewer->state, VIEW_IDLE, __ATOMIC_RELEASE);
    }
}

static void scope_view_hide(ScopeViewer *viewer) {
    if (!viewer->constructed) return;
    void (*mode)(void *, uint32_t) = SCOPE_OBJ(0x5ed9a0u);
    void (*invalid)(void *) = SCOPE_OBJ(0x3e196cu);
    void (*destroy_icon)(void *) = SCOPE_OBJ(0x3e19fcu);
    void (*destroy_image)(void *) = SCOPE_OBJ(0x7a4b5eu);
    if (viewer->constructed == 2u) {
        mode(viewer->icon, 3u);
        invalid(viewer->icon);
        destroy_icon(viewer->icon);
    }
    destroy_image(viewer->image);
    viewer->constructed = 0;
}

static uint32_t scope_view_image(ScopeViewer *viewer) {
    uint32_t params[12] __attribute__((aligned(8)));
    void (*image_init)(void *) = SCOPE_OBJ(0x7a4a1eu);
    void (*param_init)(void *, uint16_t, uint16_t, int) = SCOPE_OBJ(0x7a8242u);
    int (*create)(void *, void *) = SCOPE_OBJ(0x5ea5f0u);
    void *(*get_data)(void *) = SCOPE_OBJ(0x7a4a8cu);
    void *(*get_bitmap)(void *) = SCOPE_OBJ(0x6422e0u);
    uint32_t (*resource)(void *) = SCOPE_OBJ(0x7a4c62u);
    uint32_t (*width)(void *) = SCOPE_OBJ(0x7a4d0eu);
    uint32_t (*height)(void *) = SCOPE_OBJ(0x7a4cf2u);
    int (*stride)(void *, int16_t *) = SCOPE_OBJ(0x67ac38u);
    int (*format)(void *, uint32_t *) = SCOPE_OBJ(0x67ac98u);
    int (*extent)(void *, uint32_t *) = SCOPE_OBJ(0x67ac68u);
    int (*lock)(void *, int, void **) = SCOPE_OBJ(0x67adb8u);
    int (*unlock)(void *) = SCOPE_OBJ(0x67ade8u);
    image_init(viewer->image);
    viewer->constructed = 1;
    param_init(params, VIEW_WIDTH, VIEW_HEIGHT, 7);
    if (!create(params, viewer->image)) return 6;
    void *data = get_data(viewer->image);
    void *bitmap = data ? get_bitmap(data) : 0;
    if (!bitmap || width(viewer->image) != VIEW_WIDTH || height(viewer->image) != VIEW_HEIGHT) return 7;
    uint32_t identifier = resource(viewer->image), bytes = 0, layout = 0;
    int16_t pitch = 0;
    if (!identifier || identifier == ~0u || stride(bitmap, &pitch) || format(bitmap, &layout) || extent(bitmap, &bytes)) return 8;
    if (viewer->shown < 3u) {
        log_event("view-layout\n", 12);
        log_number(layout);
        log_number((uint32_t)pitch);
        log_number(bytes);
    }
    if (layout != 1u || pitch < VIEW_WIDTH * 2 || pitch > 512 || bytes < (uint32_t)pitch * VIEW_HEIGHT) return 9;
    void *address = 0;
    if (lock(bitmap, 0, &address)) return 10;
    if (address) {
        for (uint32_t line = 0; line < VIEW_HEIGHT; ++line)
            copy_bytes((uint8_t *)address + line * (uint32_t)pitch,
                       (const uint8_t *)(viewer->pixels + line * VIEW_WIDTH), VIEW_WIDTH * 2u);
    }
    if (unlock(bitmap) || !address) return 11;
    void *(*get_parent)(void *) = SCOPE_OBJ(0x5ed7f0u);
    void (*icon_init)(void *) = SCOPE_OBJ(0x3e1a8cu);
    void (*parent)(void *, void *) = SCOPE_OBJ(0x5ed7fau);
    void (*mode)(void *, uint32_t) = SCOPE_OBJ(0x5ed9a0u);
    void (*position)(void *, const float *) = SCOPE_OBJ(0x5ed4d4u);
    void (*scale)(void *, uint32_t) = SCOPE_OBJ(0x3e1746u);
    void (*set_size)(void *, float, float) = SCOPE_OBJ(0x3e19eau);
    void (*set_image)(void *, uint32_t, int) = SCOPE_OBJ(0x3e1768u);
    void (*update)(void *) = SCOPE_OBJ(0x3e251cu);
    void *list = (void *)(viewer->menu + 0x8358u);
    if (get_parent((void *)(viewer->menu + 0x9350u)) != list || get_parent((void *)(viewer->menu + 0x8690u)) != list) return 12;
    void *icon = viewer->icon;
    icon_init(icon);
    viewer->constructed = 2;
    mode(icon, 3);
    parent(icon, list);
    if (get_parent(icon) != list) return 13;
    const float origin[] = {152.0f, 231.0f};
    position(icon, origin);
    scale(icon, 1u);
    set_size(icon, 336.0f, 188.0f);
    set_image(icon, identifier, 0);
    mode(icon, 2);
    update(icon);
    return 0;
}

static void scope_view_text(ScopeViewer *viewer, const char *text) {
    void (*label)(void *, const char *) = (void *)0x157356d1u;
    label((void *)(viewer->menu + 0x9350u + 0x1118u + 0xb60u), text);
}

static void scope_view_cancel(ScopeViewer *viewer) {
    uint32_t state = __atomic_exchange_n(&viewer->state, VIEW_CANCELLED, __ATOMIC_ACQ_REL);
    if (state == VIEW_CANCELLED || state == VIEW_READING) return;
    scope_view_release(viewer);
    __atomic_store_n(&viewer->state, VIEW_IDLE, __ATOMIC_RELEASE);
}

static void *scope_timer_manager(void) {
    void **slot = *(void **volatile *)0x0708644cu;
    return slot ? *slot : 0;
}

static void scope_timer_stop(ScopeViewer *viewer) {
    uint32_t timer = viewer->timer;
    if (timer) {
        viewer->timer = 0;
        void (*remove)(void *, uint32_t) = SCOPE_OBJ(0x84281cu);
        void *manager = scope_timer_manager();
        if (manager) remove(manager, timer);
    }
}

void scope_menu_close(uint32_t menu) {
    ScopeViewer *viewer = VIEWER;
    if (!viewer->menu || (menu && viewer->menu != menu)) return;
    viewer->menu = 0;
    scope_timer_stop(viewer);
    scope_view_cancel(viewer);
    scope_view_hide(viewer);
    if (viewer->shown < 32u) log_event("view-closed\n", 12);
}

static void scope_view_poll(uint32_t record, void *time, ScopeViewer *viewer);

static int scope_view_timer(ScopeViewer *viewer) {
    void *manager = scope_timer_manager();
    if (!manager) return 0;
    uint32_t deadline[2];
    void (*now)(void *) = SCOPE_OBJ(0x83ff5eu);
    void (*later)(void *, uint32_t) = SCOPE_OBJ(0x8401f4u);
    uint32_t (*add)(void *, void *, void (*)(uint32_t, void *, ScopeViewer *), void *) = SCOPE_OBJ(0x8427c2u);
    now(deadline);
    later(deadline, viewer->constructed ? 500u : 100u);
    viewer->timer = add(manager, deadline, scope_view_poll, viewer);
    return viewer->timer != 0;
}

static uint32_t scope_view_status(uint32_t generation) {
    uint32_t value = __atomic_load_n(&ST->next_image, __ATOMIC_ACQUIRE);
    return (value >> 8) == (generation & 0xffffffu) ? value & 255u : 0u;
}

static void scope_view_begin(ScopeViewer *viewer) {
    viewer->ticks = 0;
    scope_view_text(viewer, viewer->language == 2u ? "Reading..." : "读取中");
    __atomic_store_n(&viewer->state, VIEW_PENDING, __ATOMIC_RELEASE);
}

static void scope_view_poll(uint32_t record, void *time, ScopeViewer *viewer) {
    if (!viewer->menu || record != viewer->timer) return;
    scope_timer_stop(viewer);
    if ((uint32_t)syscall3(224, 0, 0, 0) != viewer->thread) {
        scope_view_cancel(viewer);
        log_event("view-thread\n", 12);
        return;
    }
    uint32_t state = __atomic_load_n(&viewer->state, __ATOMIC_ACQUIRE);
    if (!scope_allowed(viewer->generation) || *(uint32_t *)(viewer->menu + 0x1f0u) != 7u) {
        scope_menu_close(viewer->menu);
        return;
    }
    if (state == VIEW_WAITING) {
        uint32_t status = scope_view_status(viewer->generation);
        if (status == 5u && scope_view_timer(viewer)) {
            scope_view_begin(viewer);
            return;
        }
        if (status != 3u) {
            scope_view_cancel(viewer);
            if (status == 2u) scope_view_text(viewer, viewer->language == 2u ? "Low memory" : "内存不足");
            else if (status == 6u) scope_view_text(viewer, viewer->language == 2u ? "Check card" : "请检查卡");
            else if (status == 5u) scope_view_text(viewer, viewer->language == 2u ? "Unavailable" : "不可用");
            else scope_view_text(viewer, viewer->language == 2u ? "Not saved" : "未另存");
            return;
        }
    }
    if (state == VIEW_WAITING || state == VIEW_PENDING || state == VIEW_READING) {
        if (++viewer->ticks < (state == VIEW_WAITING ? 600u : 150u) && scope_view_timer(viewer)) return;
        scope_view_cancel(viewer);
        scope_view_text(viewer, viewer->language == 2u ? "Timeout" : "超时");
        return;
    }
    if (state == VIEW_IDLE && viewer->constructed) {
        if (!scope_view_timer(viewer)) scope_menu_close(viewer->menu);
        return;
    }
    if (state != VIEW_READY && state != VIEW_FAILED) return;
    uint32_t error = state == VIEW_READY ? scope_view_image(viewer) : viewer->error;
    scope_view_release(viewer);
    if (!error && !scope_view_timer(viewer)) error = 14u;
    if (!error) {
        scope_view_text(viewer, viewer->selected + 21u);
        if (viewer->shown++ < 32u) log_event("view-shown\n", 11);
    } else {
        scope_view_hide(viewer);
        viewer->selected[0] = 0;
        if (error == 1u) scope_view_text(viewer, viewer->language == 2u ? "No copies" : "无副本");
        else if (error == 3u) scope_view_text(viewer, viewer->language == 2u ? "Low memory" : "内存不足");
        else if (error == VIEW_SCAN_ERROR) scope_view_text(viewer, viewer->language == 2u ? "Scan failed" : "目录读取失败");
        else if (error == VIEW_CHANGED) scope_view_text(viewer, viewer->language == 2u ? "Check copy" : "请检查副本");
        else if (error == VIEW_STALE) scope_view_text(viewer, viewer->language == 2u ? "Cancelled" : "已取消");
        else scope_view_text(viewer, viewer->language == 2u ? "Unavailable" : "无法显示");
        log_event("view-failed\n", 12);
        log_number(error);
    }
    __atomic_store_n(&viewer->state, VIEW_IDLE, __ATOMIC_RELEASE);
}

static int scope_menu_request(const uint32_t *args) {
    ScopeViewer *viewer = VIEWER;
    uint32_t menu = args[0], command = args[2];
    if (!command) {
        scope_menu_close(menu);
        return 1;
    }
    if (!menu || command > 2u || !ST->enabled || *(uint32_t *)(menu + 0x1f0u) != 7u) return 0;
    if (viewer->menu != menu) scope_menu_close(0);
    if (__atomic_load_n(&viewer->state, __ATOMIC_ACQUIRE) != VIEW_IDLE) return 0;
    if (viewer->menu == menu && command == 1u && viewer->constructed == 2u) {
        if (!scope_allowed(viewer->generation)) {
            scope_menu_close(menu);
            return 0;
        }
        scope_view_text(viewer, viewer->selected + 21u);
        return 1;
    }
    scope_timer_stop(viewer);
    uint32_t generation = __atomic_load_n(&SCOPE_GATE->generation, __ATOMIC_ACQUIRE);
    int previous = command == 2u && viewer->menu == menu && viewer->constructed == 2u &&
                   viewer->generation == generation && scope_album_path(viewer->selected);
    viewer->menu = menu;
    viewer->language = args[1];
    viewer->thread = (uint32_t)syscall3(224, 0, 0, 0);
    viewer->generation = generation;
    viewer->ticks = 0;
    scope_view_hide(viewer);
    if (previous)
        copy_bytes((uint8_t *)viewer->previous, (uint8_t *)viewer->selected, 34);
    else viewer->previous[0] = 0;
    viewer->selected[0] = 0;
    if (!scope_allowed(viewer->generation) || !scope_view_timer(viewer)) {
        scope_view_text(viewer, viewer->language == 2u ? "Unavailable" : "不可用");
        return 0;
    }
    if (scope_view_status(generation) == 3u) {
        scope_view_text(viewer, viewer->language == 2u ? "Saving copy" : "副本另存中");
        __atomic_store_n(&viewer->state, VIEW_WAITING, __ATOMIC_RELEASE);
    } else scope_view_begin(viewer);
    return 1;
}

#endif
