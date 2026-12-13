#ifndef PHOTO_SCOPE_239_COPY_H
#define PHOTO_SCOPE_239_COPY_H

#include "photo_scope_239_commit.h"
#include "photo_scope_239_raw.h"

enum { SCOPE_ABSENT = 0x80000051u, SCOPE_MAX_BYTES = 64u << 20, SCOPE_RESERVE = 64u << 20 };

typedef struct {
    uint32_t generation, input, output, read_bytes, written, checksum, detail;
} ScopeIo;

static uint32_t scope_checksum(uint32_t value, const uint8_t *data, uint32_t length) {
    static const uint32_t table[16] = {
        0, 0x1db71064, 0x3b6e20c8, 0x26d930ac, 0x76dc4190, 0x6b6b51f4, 0x4db26158, 0x5005713c,
        0xedb88320, 0xf00f9344, 0xd6d6a3e8, 0xcb61b38c, 0x9b64c2b0, 0x86d3d2d4, 0xa00ae278, 0xbdbdf21c
    };
    for (uint32_t index = 0; index < length; ++index) {
        value ^= data[index];
        value = (value >> 4) ^ table[value & 15u];
        value = (value >> 4) ^ table[value & 15u];
    }
    return value;
}

static int scope_read(void *context, uint8_t *data, uint32_t length) {
    ScopeIo *io = context;
    if (!length || length > 8192u || !scope_allowed(io->generation)) return -1;
    int count = scope_fs_read(io->input, data, length);
    if (count <= 0 || (uint32_t)count > length) {
        io->detail = (uint32_t)count;
        return -1;
    }
    io->read_bytes += (uint32_t)count;
    return count;
}

static int scope_write(void *context, const uint8_t *data, uint32_t length) {
    ScopeIo *io = context;
    if (!length || length > 8192u || !scope_allowed(io->generation)) return -1;
    int count = scope_fs_write(io->output, data, length);
    if (count != (int)length) {
        io->detail = (uint32_t)count;
        return -1;
    }
    io->checksum = scope_checksum(io->checksum, data, length);
    io->written += length;
    return count;
}

typedef struct {
    uint32_t fields[8];
} ScopeIdentity;

static uint32_t scope_stat(const char *path, uint32_t *size, ScopeIdentity *identity) {
    uint32_t fields[16] __attribute__((aligned(8)));
    uint32_t result = scope_fs_stat(path, fields);
    if (result) return result;
    if (fields[1] || fields[0] > SCOPE_MAX_BYTES || (((uint8_t *)fields)[30] & 0x18u)) return 1;
    *size = fields[0];
    if (identity) {
        for (uint32_t index = 0; index < 8; ++index) identity->fields[index] = fields[index];
    }
    return 0;
}

static uint32_t scope_size(const char *path, uint32_t *size) {
    return scope_stat(path, size, 0);
}

static int scope_unchanged(const char *path, const ScopeIdentity *identity) {
    ScopeIdentity latest;
    uint32_t size;
    if (scope_stat(path, &size, &latest)) return 0;
    for (uint32_t index = 0; index < 8; ++index)
        if (latest.fields[index] != identity->fields[index]) return 0;
    return 1;
}

static int scope_directory(ScopeIo *io, const char *path) {
    uint32_t fields[16] __attribute__((aligned(8)));
    if (!scope_allowed(io->generation)) return 0;
    io->detail = scope_fs_stat(path, fields);
    if (!io->detail) return (((uint8_t *)fields)[30] & 0x18u) == 0x10u;
    if (io->detail != SCOPE_ABSENT || !scope_allowed(io->generation)) return 0;
    io->detail = scope_fs_mkdir(path);
    return !io->detail;
}

static int scope_room(ScopeIo *io, char drive, uint32_t needed) {
    uint32_t space[16] __attribute__((aligned(8)));
    if (!scope_allowed(io->generation)) return 0;
    io->detail = scope_fs_free((uint32_t)drive, space);
    if (io->detail || !space[0] || space[1] > space[0] || space[3] != 512u ||
        !space[4] || space[4] > 65536u || (space[4] & (space[4] - 1u))) return 0;
    return (uint64_t)space[1] * space[4] * 512u >= needed + SCOPE_RESERVE;
}

static int scope_verify(ScopeIo *io, const char *path, uint8_t *scratch, ScopeIdentity *identity) {
    uint32_t size = 0, checksum = ~0u;
    if (!scope_allowed(io->generation) || scope_stat(path, &size, identity) || size != io->written ||
        !scope_allowed(io->generation) || scope_fs_open(path, &io->input, 1u)) return 0;
    while (size) {
        int count = scope_read(io, scratch, size > 8192u ? 8192u : size);
        if (count <= 0) break;
        checksum = scope_checksum(checksum, scratch, (uint32_t)count);
        size -= (uint32_t)count;
    }
    return !scope_fs_close(io->input) && !size && checksum == io->checksum;
}

static void scope_target(char *target, const char *source) {
    target[0] = source[0];
    for (uint32_t index = 0; index < 10u; ++index) target[1 + index] = ":\\SCOPE239"[index];
    for (uint32_t index = 0; index < 23u; ++index) target[11 + index] = source[7 + index];
}

static int scope_copy(const ScopeJob *job, ScopeIo *io, uint8_t *scratch, uint32_t capacity) {
    char target[34], temporary[34], raw[30];
    ScopeIdentity original, paired, verified;
    uint32_t size = 0, other = 0, raw_size = 0;
    io->generation = job->generation;
    io->checksum = ~0u;
    io->read_bytes = io->written = io->detail = 0;
    if (capacity < photo_scope_239_picture_bytes() || capacity < 8192u || !scope_allowed(io->generation)) return 1;
    if (scope_stat(job->path, &size, &original) || !size || !scope_room(io, job->path[0], size)) return 2;
    if (job->paired) {
        for (uint32_t index = 0; index < 26u; ++index) raw[index] = job->path[index];
        for (uint32_t index = 0; index < 4u; ++index) raw[26 + index] = "ARW"[index];
        if (!scope_allowed(io->generation) || scope_stat(raw, &raw_size, &paired) || !raw_size ||
            !scope_allowed(io->generation) || scope_fs_open(raw, &io->input, 1u)) return 3;
        int valid = scope_raw_valid(io, scope_read, raw_size, scratch, 8192u);
        if (scope_fs_close(io->input) || !valid) return 4;
    }
    scope_target(target, job->path);
    target[11] = 0;
    if (!scope_directory(io, target)) return 5;
    target[11] = '\\';
    target[20] = 0;
    if (!scope_directory(io, target)) return 6;
    target[20] = '\\';
    if (!scope_allowed(io->generation) || scope_size(target, &other) != SCOPE_ABSENT) return 7;
    for (uint32_t index = 0; index < sizeof(target); ++index) temporary[index] = target[index];
    temporary[30] = 'T';
    temporary[31] = 'M';
    for (uint32_t attempt = 0; attempt < 8u; ++attempt) {
        temporary[32] = (char)('0' + attempt);
        if (!scope_allowed(io->generation)) return 8;
        uint32_t status = scope_size(temporary, &other);
        if (status == SCOPE_ABSENT) break;
        if (status || attempt == 7u) return 8;
    }
    if (!scope_allowed(io->generation) || scope_fs_open(job->path, &io->input, 1u)) return 9;
    if (!scope_allowed(io->generation) || scope_size(temporary, &other) != SCOPE_ABSENT ||
        !scope_allowed(io->generation) || (io->detail = scope_fs_open(temporary, &io->output, 6u))) {
        scope_fs_close(io->input);
        return 10;
    }
    if (!scope_allowed(io->generation) || scope_size(temporary, &other) || other || !scope_allowed(io->generation)) {
        scope_fs_close(io->output);
        scope_fs_close(io->input);
        return 10;
    }
    io->read_bytes = 0;
    int bytes = photo_scope_239_picture(scratch, capacity, size, scope_read, scope_write, io);
    int error = bytes <= 0 || (uint32_t)bytes != io->written || io->read_bytes != size ? 11 : 0;
    if (!error && (!scope_allowed(io->generation) || (io->detail = scope_fs_flush(io->output)))) error = 12;
    if (scope_fs_close(io->output) && !error) error = 13;
    if (scope_fs_close(io->input) && !error) error = 14;
    if (error) return error;
    if (!scope_verify(io, temporary, scratch, &verified)) return 15;
    if (!scope_allowed(io->generation) || !scope_unchanged(job->path, &original) ||
        (job->paired && (!scope_allowed(io->generation) || !scope_unchanged(raw, &paired))) ||
        !scope_allowed(io->generation) || !scope_unchanged(temporary, &verified) ||
        !scope_allowed(io->generation) || scope_size(target, &other) != SCOPE_ABSENT ||
        !scope_allowed(io->generation)) return 16;
    io->detail = scope_fs_rename(temporary, target + 21);
    if (io->detail) return 17;
    if (!scope_allowed(io->generation) || scope_size(target, &other) || other != io->written ||
        !scope_allowed(io->generation)) return 18;
    return 0;
}

#endif
