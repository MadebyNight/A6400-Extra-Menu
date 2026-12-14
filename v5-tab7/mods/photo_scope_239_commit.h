#ifndef PHOTO_SCOPE_239_COMMIT_H
#define PHOTO_SCOPE_239_COMMIT_H

#include <stdint.h>

typedef struct {
    uint32_t generation, handle, owner, paired;
    char path[30];
} ScopeJob;

enum { SCOPE_IDLE, SCOPE_STARTED, SCOPE_OPEN, SCOPE_CLOSED, SCOPE_WAIT, SCOPE_READY, SCOPE_RECORDED };

typedef struct {
    uint32_t generation, lock, phase, active, running, pending;
    ScopeJob job;
    uint32_t capture_id, history_volume;
} ScopeGate;

static int scope_lock(ScopeGate *gate) {
    return !__atomic_exchange_n(&gate->lock, 1u, __ATOMIC_ACQUIRE);
}

static void scope_unlock(ScopeGate *gate) {
    __atomic_store_n(&gate->lock, 0u, __ATOMIC_RELEASE);
}

static uint32_t scope_cancel(ScopeGate *gate) {
    return __atomic_add_fetch(&gate->generation, 1u, __ATOMIC_ACQ_REL);
}

static int scope_current(const ScopeGate *gate, uint32_t generation) {
    return __atomic_load_n(&gate->active, __ATOMIC_ACQUIRE) &&
           __atomic_load_n(&gate->generation, __ATOMIC_ACQUIRE) == generation;
}

static void scope_switch(ScopeGate *gate, uint32_t active) {
    __atomic_store_n(&gate->active, 0u, __ATOMIC_RELEASE);
    scope_cancel(gate);
    if (active) __atomic_store_n(&gate->active, 1u, __ATOMIC_RELEASE);
}

static int scope_event(ScopeGate *gate) {
    if (!scope_lock(gate)) {
        scope_cancel(gate);
        return 0;
    }
    if (!scope_current(gate, gate->job.generation)) {
        scope_unlock(gate);
        return 0;
    }
    return 1;
}

static void scope_begin(ScopeGate *gate, uint32_t count) {
    uint32_t generation = scope_cancel(gate);
    if (count != 1u || !scope_current(gate, generation) || !scope_lock(gate)) return;
    __atomic_store_n(&gate->pending, 0u, __ATOMIC_RELEASE);
    if (gate->job.generation == generation - 1u && gate->phase >= SCOPE_OPEN && gate->phase != SCOPE_READY) {
        gate->phase = SCOPE_IDLE;
        scope_unlock(gate);
        return;
    }
    gate->job.generation = generation;
    gate->phase = SCOPE_STARTED;
    scope_unlock(gate);
}

static int scope_equal(const char *left, const char *right, uint32_t length) {
    for (uint32_t index = 0; index < length; ++index)
        if (!left[index] || left[index] != right[index]) return 0;
    return 1;
}

static int scope_dcf(const char *name) {
    for (uint32_t index = 0; index < 17u; ++index) {
        char byte = name[index];
        if (index == 8u) {
            if (byte != '\\') return 0;
        } else if (byte < '0' || byte > '9') {
            if (index < 3u || index >= 13u || ((byte < 'A' || byte > 'Z') && byte != '_')) return 0;
        }
    }
    return name[0] != '0' && scope_equal(name + 17, ".JPG", 4) && !name[21];
}

static void scope_opened(ScopeGate *gate, int status, const char *path, const uint32_t *handle, uint32_t mode) {
    if (!(mode & 2u) || !path || (path[0] != 'A' && path[0] != 'B') ||
        !scope_equal(path + 1, ":\\DCIM\\", 7) || !scope_event(gate)) return;
    if (gate->phase != SCOPE_STARTED || status || mode != 7u || !handle || !*handle || !scope_dcf(path + 8)) {
        scope_cancel(gate);
    } else {
        for (uint32_t index = 0; index < sizeof(gate->job.path); ++index) gate->job.path[index] = path[index];
        gate->job.handle = *handle;
        gate->phase = SCOPE_OPEN;
    }
    scope_unlock(gate);
}

static void scope_closed(ScopeGate *gate, int status, uint32_t handle) {
    if (!scope_event(gate)) return;
    if (gate->phase == SCOPE_OPEN && handle == gate->job.handle) {
        gate->phase = status ? SCOPE_IDLE : SCOPE_CLOSED;
    }
    scope_unlock(gate);
}

static int scope_reported(const ScopeJob *job, const char *reported) {
    if (!reported || !scope_equal(reported, "ms:/DCIM/", 9)) return 0;
    for (uint32_t index = 8; index < 25u; ++index)
        if (reported[index + 1] != (index == 16u ? '/' : job->path[index])) return 0;
    if (scope_equal(reported + 26, ".JPG", 4) && !reported[30]) return 1;
    if (scope_equal(reported + 26, ".ARW", 4) && !reported[30]) return 2;
    return 0;
}

static void scope_recorded(ScopeGate *gate, uint32_t capture_id, uint32_t category) {
    if (!scope_event(gate)) return;
    if (gate->phase == SCOPE_CLOSED && !category) {
        gate->capture_id = capture_id;
        gate->phase = SCOPE_RECORDED;
    } else gate->phase = SCOPE_IDLE;
    scope_unlock(gate);
}

static void scope_written(ScopeGate *gate, uint32_t owner, const uint32_t *response, const char *reported) {
    if (!scope_event(gate)) return;
    int kind = 0;
    if (gate->phase == SCOPE_RECORDED && owner && response && !response[0] && response[17] == 1u &&
        !response[1] && response[2] == gate->capture_id && !response[3] && !response[4] && !(response[7] & 255u))
        kind = scope_reported(&gate->job, reported);
    gate->phase = kind ? SCOPE_WAIT : SCOPE_IDLE;
    gate->job.paired = kind == 2;
    gate->job.owner = owner;
    scope_unlock(gate);
}

static void scope_flushed(ScopeGate *gate, uint32_t owner, const uint32_t *response,
                          void (*queued)(uint32_t)) {
    if (!scope_event(gate)) return;
    if (gate->phase == SCOPE_WAIT) {
        if (owner != gate->job.owner || !response || response[4] != 1u || response[0] || (response[1] & 255u) > 1u)
            gate->phase = SCOPE_IDLE;
        else if (response[1] & 1u) {
            gate->phase = SCOPE_READY;
            if (queued) queued(gate->job.generation);
            __atomic_store_n(&gate->pending, 1u, __ATOMIC_RELEASE);
        }
    }
    scope_unlock(gate);
}

static int scope_take(ScopeGate *gate, ScopeJob *job) {
    if (!__atomic_load_n(&gate->pending, __ATOMIC_ACQUIRE) || !scope_lock(gate)) return 0;
    __atomic_store_n(&gate->pending, 0u, __ATOMIC_RELEASE);
    int ready = gate->phase == SCOPE_READY && scope_current(gate, gate->job.generation);
    if (ready) {
        const uint8_t *source = (const uint8_t *)&gate->job;
        for (uint32_t index = 0; index < sizeof(*job); ++index) ((uint8_t *)job)[index] = source[index];
        gate->phase = SCOPE_IDLE;
    }
    scope_unlock(gate);
    return ready;
}

#endif
