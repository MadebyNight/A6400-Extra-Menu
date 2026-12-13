#ifndef PHOTO_SCOPE_239_TRACE_H
#define PHOTO_SCOPE_239_TRACE_H

typedef struct {
    long fd;
    uint32_t start, slot;
    char record[48];
} PhotoTrace;

static void trace_hex(char *output, uint32_t value) {
    for (uint32_t index = 0; index < 8u; ++index)
        output[index] = "0123456789abcdef"[(value >> (28u - index * 4u)) & 15u];
}

static void trace_checksum(char *record) {
    uint32_t hash = 0x811c9dc5u;
    for (uint32_t index = 0; index < 40u; ++index)
        hash = (hash ^ (uint8_t)record[index]) * 0x01000193u;
    trace_hex(record + 40, hash);
}

static void trace_close(PhotoTrace *trace) {
    if (trace->fd >= 0) syscall3(6, trace->fd, 0, 0);
    trace->fd = -1;
}

static int trace_record(PhotoTrace *trace, int failed) {
    if (trace->fd < 0 || trace->slot >= 7u) return 0;
    uint32_t slot = ++trace->slot;
    trace_hex(trace->record + 16, slot | (failed ? 0x80000000u : 0u));
    trace_hex(trace->record + 24, monotonic_ms() - trace->start);
    trace_hex(trace->record + 32, ST->free_kib);
    trace_checksum(trace->record);
    long offset = (long)(slot * 512u);
    if (syscall3(19, trace->fd, offset, 0) != offset) goto error;
    uint32_t used = 0;
    for (uint32_t attempt = 0; used < sizeof(trace->record) && attempt < 8u; ++attempt) {
        long count = syscall3(4, trace->fd, (long)(trace->record + used), sizeof(trace->record) - used);
        if (count == -4) continue;
        if (count <= 0 || (uint32_t)count > sizeof(trace->record) - used) goto error;
        used += (uint32_t)count;
    }
    if (used == sizeof(trace->record) && !syscall3(118, trace->fd, 0, 0)) return 1;
error:
    trace_close(trace);
    log_event("trace-error\n", 12);
    return 0;
}

static int trace_begin(PhotoTrace *trace, uint32_t start) {
    char ticket[9];
    long arm = syscall3(5, (long)"/tmp_bt/mods/photo239-443.arm", 0104000, 0);
    if (arm < 0) return 0;
    long length = syscall3(3, arm, (long)ticket, sizeof(ticket));
    syscall3(6, arm, 0, 0);
    if (length != 8) return 0;
    long fd = syscall3(5, (long)"/tmp/photo239-443.once", 0104002, 0);
    if (fd < 0) return 0;
    trace->fd = fd;
    trace->start = start;
    if (syscall3(143, fd, 6, 0) || syscall3(19, fd, 0, 2) != 4096 || syscall3(19, fd, 0, 0)) goto reject;
    char block[128];
    for (uint32_t offset = 0; offset < 4096u; offset += sizeof(block)) {
        if (syscall3(3, fd, (long)block, sizeof(block)) != sizeof(block)) goto reject;
        if (!offset) {
            uint32_t nonzero = 0;
            for (uint32_t index = 0; index < 8u; ++index) {
                if (block[index] != "P2390001"[index] || block[index + 8u] != ticket[index]) goto reject;
                char digit = block[index + 8u];
                if (!(digit >= '0' && digit <= '9') && !(digit >= 'a' && digit <= 'f')) goto reject;
                nonzero |= digit != '0';
            }
            if (!nonzero) goto reject;
            for (uint32_t index = 16u; index < 40u; ++index) if (block[index] != '0') goto reject;
            for (uint32_t index = 0; index < 40u; ++index) trace->record[index] = block[index];
            trace_checksum(trace->record);
            for (uint32_t index = 40u; index < 48u; ++index) if (trace->record[index] != block[index]) goto reject;
        }
        for (uint32_t index = offset ? 0u : 48u; index < sizeof(block); ++index)
            if (block[index]) goto reject;
    }
    ST->free_kib = capture_free_kib();
    return trace_record(trace, 0);
reject:
    trace_close(trace);
    return 0;
}

#endif
