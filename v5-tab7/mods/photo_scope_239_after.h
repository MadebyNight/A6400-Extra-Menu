#include "photo_scope_239_commit.h"

enum { SCOPE_STACK = 32768u, SCOPE_CAPACITY = 60u * 1024u, SCOPE_NATIVE_MARGIN = 32768u };

#define SCOPE_GATE ((ScopeGate *)(__smod_bss + 2560u))
_Static_assert(sizeof(ScopeGate) <= 2688u - 2560u, "Scope gate overflow");

#define scope_fs_stat ((uint32_t (*)(const char *, uint32_t *))0x04cf8545u)
#define scope_fs_free ((uint32_t (*)(uint32_t, uint32_t *))0x04cf8badu)
#define scope_fs_open ((uint32_t (*)(const char *, uint32_t *, uint32_t))0x04cf9f85u)
#define scope_fs_close ((uint32_t (*)(uint32_t))0x04cf6389u)
#define scope_fs_read ((int (*)(uint32_t, uint8_t *, uint32_t))0x04cf6589u)
#define scope_fs_write ((int (*)(uint32_t, const uint8_t *, uint32_t))0x04cf67b1u)
#define scope_fs_flush ((uint32_t (*)(uint32_t))0x04cf7329u)
#define scope_fs_mkdir ((uint32_t (*)(const char *))0x04cf7e6du)
#define scope_fs_rename ((uint32_t (*)(const char *, const char *))0x04cf7c69u)
#define scope_fs_first ((uint32_t (*)(const char *, uint32_t, void *))0x04cf7479u)
#define scope_fs_next ((uint32_t (*)(void *))0x04cf7635u)

extern uint32_t photo_scope_239_picture_bytes(void);
extern int photo_scope_239_picture(void *, uint32_t, uint32_t, int (*)(void *, uint8_t *, uint32_t),
                                   int (*)(void *, const uint8_t *, uint32_t), void *);

static void scope_status(uint32_t generation, uint32_t status) {
    uint32_t expected = __atomic_load_n(&ST->next_image, __ATOMIC_ACQUIRE);
    if ((expected >> 8) != (generation & 0xffffffu) || !scope_current(SCOPE_GATE, generation)) return;
    __atomic_compare_exchange_n(&ST->next_image, &expected, (generation << 8) | status, 0, __ATOMIC_RELEASE, __ATOMIC_RELAXED);
}

void scope_note_start(uint32_t count) {
    scope_begin(SCOPE_GATE, count);
    uint32_t generation = __atomic_load_n(&SCOPE_GATE->generation, __ATOMIC_ACQUIRE);
    if (scope_current(SCOPE_GATE, generation)) __atomic_store_n(&ST->next_image, (generation << 8) | 4u, __ATOMIC_RELEASE);
}

void scope_note_open(int status, const char *path, const uint32_t *handle, uint32_t mode) {
    scope_opened(SCOPE_GATE, status, path, handle, mode);
}

void scope_note_close(int status, uint32_t handle) {
    scope_closed(SCOPE_GATE, status, handle);
}

void scope_note_record(uint32_t capture_id, uint32_t category) {
    scope_recorded(SCOPE_GATE, capture_id, category);
}

void scope_note_write(uint32_t owner, const uint32_t *response) {
    scope_written(SCOPE_GATE, owner, response, response ? (const char *)response[8] : 0);
}

static void scope_queued(uint32_t generation) {
    scope_status(generation, 3u);
}

void scope_note_flush(uint32_t owner, const uint32_t *response) {
    scope_flushed(SCOPE_GATE, owner, response, scope_queued);
}

void scope_note_unmount(void) {
    uint32_t generation = scope_cancel(SCOPE_GATE);
    __atomic_store_n(&SCOPE_GATE->history_volume, generation << 1, __ATOMIC_RELEASE);
    if (scope_current(SCOPE_GATE, generation)) __atomic_store_n(&ST->next_image, generation << 8, __ATOMIC_RELEASE);
}

static __attribute__((noinline)) int scope_allowed(uint32_t generation) {
    uint32_t (*movie_mode)(void) = (void *)0x1573a2d0u;
    if (!scope_current(SCOPE_GATE, generation)) return 0;
    if (!movie_mode()) return 1;
    uint32_t saving = (generation << 8) | 3u;
    __atomic_compare_exchange_n(&ST->next_image, &saving, (generation << 8) | 4u, 0,
                                __ATOMIC_RELEASE, __ATOMIC_RELAXED);
    __atomic_compare_exchange_n(&SCOPE_GATE->generation, &generation, generation + 1u, 0,
                                __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
    return 0;
}

#include "photo_scope_239_copy.h"
#include "photo_scope_239_viewer.h"

static void scope_pause(void) {
    uint32_t delay[2] = {0, 50000000u};
    syscall3(162, (long)delay, 0, 0);
}

static void scope_process(const ScopeJob *job, uint8_t *scratch, ScopeRecent *recent) {
    recent->size = 0;
    for (uint32_t attempt = 0; attempt < 40u; ++attempt) {
        if (!scope_allowed(job->generation)) return;
        if (capture_free_kib() >= NORMAL_LOW_KIB + SCOPE_NATIVE_MARGIN / 1024u) break;
        scope_pause();
    }
    if (!has_capture_memory(SCOPE_NATIVE_MARGIN, NORMAL_LOW_KIB)) {
        scope_status(job->generation, 2u);
        return;
    }
    ScopeIo io;
    uint32_t started = monotonic_ms();
    int status = scope_copy(job, &io, scratch, SCOPE_CAPACITY);
    uint32_t volume = __atomic_load_n(&SCOPE_GATE->history_volume, __ATOMIC_ACQUIRE);
    if (!status && scope_current(SCOPE_GATE, job->generation)) {
        uint32_t updated = (volume & ~1u) | (job->path[0] == 'B');
        __atomic_compare_exchange_n(&SCOPE_GATE->history_volume, &volume, updated, 0,
                                    __ATOMIC_RELEASE, __ATOMIC_RELAXED);
        scope_target(recent->path, job->path);
        recent->generation = job->generation;
        recent->checksum = io.checksum;
        recent->size = io.written;
    }
    scope_status(job->generation, status == 18 ? 6u : status ? 4u : 5u);
    if (ST->completed + ST->errors < 32u) {
        log_event("copy-ms\n", 8);
        log_number(monotonic_ms() - started);
        log_number(status);
        log_number(io.detail);
        log_number(io.written);
        log_number(~io.checksum);
    }
    if (status) {
        if (++ST->errors <= 32u) log_event("copy-failed\n", 12);
    } else if (++ST->completed <= 32u) log_event("copy-saved\n", 11);
}

static void *scope_worker(void *scratch) {
    ScopeGate *gate = SCOPE_GATE;
    ScopeRecent recent;
    recent.size = 0;
    int priority = 0;
    if (syscall3(156, 0, 0, (long)&priority) || syscall3(97, 0, 0, 10)) {
        log_event("worker-scheduler\n", 17);
        scope_switch(gate, 0u);
        __atomic_store_n(&ST->next_image, 1u, __ATOMIC_RELEASE);
        __atomic_store_n(&gate->running, 0u, __ATOMIC_RELEASE);
        syscall3(91, (long)scratch, SCOPE_CAPACITY, 0);
        return 0;
    }
    for (;;) {
        if (!__atomic_load_n(&gate->active, __ATOMIC_ACQUIRE)) {
            __atomic_store_n(&gate->running, 0u, __ATOMIC_RELEASE);
            if (!__atomic_load_n(&gate->active, __ATOMIC_ACQUIRE) ||
                __atomic_exchange_n(&gate->running, 1u, __ATOMIC_ACQ_REL)) break;
        }
        ScopeJob job;
        if (scope_take(gate, &job)) scope_process(&job, scratch, &recent);
        else scope_view_work(scratch, &recent);
        scope_pause();
    }
    syscall3(91, (long)scratch, SCOPE_CAPACITY, 0);
    return 0;
}

static int scope_start_worker(void) {
    int (*init)(void *) = (void *)0x0407f25du;
    int (*set_detached)(void *, int) = (void *)0x0407f2a9u;
    int (*set_stack)(void *, uint32_t) = (void *)0x0407f3d9u;
    int (*create)(uint32_t *, void *, void *(*)(void *), void *) = (void *)0x0407e2f1u;
    int (*destroy)(void *) = (void *)0x0407f291u;
    uint32_t attributes[16] __attribute__((aligned(8))), thread;
    ScopeGate *gate = SCOPE_GATE;
    __atomic_store_n(&ST->next_image, 0u, __ATOMIC_RELEASE);
    if (!supported_library("/usr/lib/libInfraFsys.so", 411548u, 0xab9d6636u) ||
        !supported_library("/lib/libpthread-2.11.2.so", 67980u, 0x4c3e6e7bu) ||
        photo_scope_239_picture_bytes() > SCOPE_CAPACITY || photo_scope_239_preview_bytes() > SCOPE_CAPACITY) return 0;
    scope_switch(gate, 1u);
    if (__atomic_exchange_n(&gate->running, 1u, __ATOMIC_ACQ_REL)) return 1;
    uint8_t *scratch = has_capture_memory(SCOPE_STACK + SCOPE_CAPACITY + SCOPE_NATIVE_MARGIN, NORMAL_LOW_KIB) ?
                       allocate(0, SCOPE_CAPACITY) : 0;
    if (scratch && !init(attributes)) {
        for (uint32_t index = 0; index < SCOPE_CAPACITY; index += 4096u) ((volatile uint8_t *)scratch)[index] = 0;
        int result = set_detached(attributes, 1) || set_stack(attributes, SCOPE_STACK) ||
                     create(&thread, attributes, scope_worker, scratch);
        destroy(attributes);
        if (!result) return 1;
    }
    if (scratch) syscall3(91, (long)scratch, SCOPE_CAPACITY, 0);
    scope_switch(gate, 0u);
    __atomic_store_n(&gate->running, 0u, __ATOMIC_RELEASE);
    return 0;
}
