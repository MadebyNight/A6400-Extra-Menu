#ifndef PHOTO_SCOPE_239_ALBUM_H
#define PHOTO_SCOPE_239_ALBUM_H

#include <stdint.h>

enum {
    SCOPE_ALBUM_FIND_BYTES = 2088, SCOPE_ALBUM_END = 2,
    SCOPE_ALBUM_MAX_DIRS = 1024, SCOPE_ALBUM_MAX_CALLS = 32768
};
enum { SCOPE_ALBUM_CANCELLED = -2, SCOPE_ALBUM_ERROR = -1, SCOPE_ALBUM_EMPTY = 0, SCOPE_ALBUM_FOUND = 1 };

static int scope_album_stem(const char *name, int directory) {
    if (directory && name[0] == '0') return 0;
    for (uint32_t index = 0; index < 8u; ++index) {
        char byte = name[index];
        if (byte >= '0' && byte <= '9') continue;
        if ((directory ? index < 3u : index >= 4u) ||
            ((byte < 'A' || byte > 'Z') && byte != '_')) return 0;
    }
    return 1;
}

static int scope_album_jpg(const char *name) {
    return scope_album_stem(name, 0) && name[8] == '.' && name[9] == 'J' &&
           name[10] == 'P' && name[11] == 'G' && !name[12];
}

static int scope_album_path(const char *path) {
    if (path[0] != 'A' && path[0] != 'B') return 0;
    for (uint32_t index = 1; index < 12u; ++index)
        if (path[index] != "A:\\SCOPE239\\"[index]) return 0;
    return scope_album_stem(path + 12, 1) && path[20] == '\\' && scope_album_jpg(path + 21);
}

static int scope_album_less(const char *left, const char *right) {
    for (uint32_t index = 12; index < 29u; ++index)
        if (left[index] != right[index]) return left[index] < right[index];
    return 0;
}

static const char *scope_album_name(const uint8_t *record) {
    uintptr_t address;
    for (uint32_t index = 0; index < sizeof(address); ++index)
        ((uint8_t *)&address)[index] = record[index];
    if (address == (uintptr_t)(record + 1186u)) return (const char *)record + 1186u;
    if (address == (uintptr_t)(record + 1199u)) return (const char *)record + 1199u;
    return 0;
}

static int scope_album_file(const uint8_t *record) {
    if (record[38] & 0x9eu) return 0;
    uint64_t size;
    for (uint32_t index = 0; index < sizeof(size); ++index)
        ((uint8_t *)&size)[index] = record[8u + index];
    return size >= 4u && size <= (64u << 20);
}

static int scope_album_select(char target[34], char drive, const char *before, uint8_t *scratch,
                              uint32_t capacity, uint32_t generation) {
    if (!target || !scratch || ((uintptr_t)scratch & 7u) || capacity < SCOPE_ALBUM_FIND_BYTES + 8u ||
        (drive != 'A' && drive != 'B') || (before && (!scope_album_path(before) || before[0] != drive)))
        return SCOPE_ALBUM_ERROR;
    char *folders = (char *)scratch + SCOPE_ALBUM_FIND_BYTES;
    uint32_t available = (capacity - SCOPE_ALBUM_FIND_BYTES) / 8u;
    uint32_t count = 0, calls = 0;
    char path[34], best[34];
    int found = 0, previous = 0;
    path[0] = drive;
    for (uint32_t index = 1; index < 12u; ++index) path[index] = "A:\\SCOPE239\\"[index];
    for (uint32_t pass = 0; pass <= count; ++pass) {
        if (pass) {
            for (uint32_t index = 0; index < 8u; ++index)
                path[12u + index] = folders[(pass - 1u) * 8u + index];
            path[20] = '\\';
        }
        uint32_t start = pass ? 21u : 12u;
        path[start] = '*';
        path[start + 1u] = 0;
        for (uint32_t entry = 0; ; ++entry) {
            if (calls >= SCOPE_ALBUM_MAX_CALLS) return SCOPE_ALBUM_ERROR;
            if (!scope_allowed(generation)) return SCOPE_ALBUM_CANCELLED;
            ++calls;
            uint32_t status = entry ? scope_fs_next(scratch) : scope_fs_first(path, 128u, scratch);
            if (status == SCOPE_ALBUM_END) break;
            if (status) return SCOPE_ALBUM_ERROR;
            const char *name = scope_album_name(scratch);
            if (!name) return SCOPE_ALBUM_ERROR;
            if (!pass) {
                if ((scratch[38] & 0x9eu) != 0x10u || !scope_album_stem(name, 1) || name[8]) continue;
                if (count >= available || count >= SCOPE_ALBUM_MAX_DIRS) return SCOPE_ALBUM_ERROR;
                for (uint32_t index = 0; index < 8u; ++index) folders[count * 8u + index] = name[index];
                ++count;
            } else if (scope_album_file(scratch) && scope_album_jpg(name)) {
                for (uint32_t index = 0; index < 13u; ++index) path[21u + index] = name[index];
                int earlier = before && scope_album_less(path, before);
                if (!found || earlier > previous || (earlier == previous && scope_album_less(best, path))) {
                    for (uint32_t index = 0; index < sizeof(best); ++index) best[index] = path[index];
                    previous = earlier;
                    found = 1;
                }
            }
        }
    }
    if (!scope_allowed(generation)) return SCOPE_ALBUM_CANCELLED;
    if (!found) return SCOPE_ALBUM_EMPTY;
    for (uint32_t index = 0; index < sizeof(best); ++index) target[index] = best[index];
    return SCOPE_ALBUM_FOUND;
}

#endif
