#include "photo_scope_239_commit.h"

typedef struct {
    uint32_t (*stat)(const char *, uint32_t *);
    uint32_t (*free_space)(uint32_t, uint32_t *);
    uint32_t (*mkdir)(const char *);
    uint32_t (*open)(const char *, uint32_t *, uint32_t);
    int (*read)(uint32_t, uint8_t *, uint32_t);
    int (*write)(uint32_t, const uint8_t *, uint32_t);
    uint32_t (*flush)(uint32_t);
    uint32_t (*close)(uint32_t);
    uint32_t (*rename)(const char *, const char *);
} HostFs;

static ScopeGate gate;
static ScopeJob job;
static int recording;
static const HostFs *card;

#define scope_fs_stat card->stat
#define scope_fs_free card->free_space
#define scope_fs_mkdir card->mkdir
#define scope_fs_open card->open
#define scope_fs_read card->read
#define scope_fs_write card->write
#define scope_fs_flush card->flush
#define scope_fs_close card->close
#define scope_fs_rename card->rename

static int scope_allowed(uint32_t generation) {
    return scope_current(&gate, generation) && !recording;
}

enum { BLOCK = 8192, PREFIX = 17 };

static uint32_t photo_scope_239_picture_bytes(void) {
    return BLOCK;
}

static int photo_scope_239_picture(void *scratch, uint32_t capacity, uint32_t size,
                                   int (*read_chunk)(void *, uint8_t *, uint32_t),
                                   int (*write_chunk)(void *, const uint8_t *, uint32_t), void *context) {
    uint8_t *buffer = scratch;
    uint32_t skip = PREFIX;
    if (capacity < BLOCK || size <= skip) return -1;
    uint32_t remaining = size;
    while (remaining) {
        uint32_t request = remaining > BLOCK ? BLOCK : remaining;
        int received = read_chunk(context, buffer, request);
        if (received <= 0 || (uint32_t)received > request) return -1;
        uint32_t offset = skip < (uint32_t)received ? skip : (uint32_t)received;
        uint32_t length = (uint32_t)received - offset;
        if (length && write_chunk(context, buffer + offset, length) != (int)length) return -1;
        skip -= offset;
        remaining -= (uint32_t)received;
    }
    return (int)(size - PREFIX);
}

#include "photo_scope_239_copy.h"

void host_reset(void) {
    gate = (ScopeGate){0};
    job = (ScopeJob){0};
    recording = 0;
}

void host_switch(uint32_t active) {
    scope_switch(&gate, active);
}

void host_unmount(void) {
    scope_cancel(&gate);
}

void host_record(void) {
    recording = 1;
}

void host_begin(uint32_t count) {
    scope_begin(&gate, count);
}

void host_opened(int status, const char *path, const uint32_t *handle, uint32_t mode) {
    scope_opened(&gate, status, path, handle, mode);
}

void host_closed(int status, uint32_t handle) {
    scope_closed(&gate, status, handle);
}

void host_recorded(uint32_t capture_id, uint32_t category) {
    scope_recorded(&gate, capture_id, category);
}

void host_written(uint32_t owner, const uint32_t *response, const char *reported) {
    scope_written(&gate, owner, response, reported);
}

void host_flushed(uint32_t owner, const uint32_t *response) {
    scope_flushed(&gate, owner, response, 0);
}

const char *host_take(void) {
    return scope_take(&gate, &job) ? job.path : 0;
}

int host_copy(const HostFs *storage, uint32_t capacity, uint32_t *written, uint32_t *crc) {
    uint8_t scratch[BLOCK];
    ScopeIo io = {0};
    if (capacity > sizeof(scratch)) return -1;
    card = storage;
    int status = scope_copy(&job, &io, scratch, capacity);
    card = 0;
    *written = io.written;
    *crc = ~io.checksum;
    return status;
}
