#ifndef PHOTO_SCOPE_239_RAW_H
#define PHOTO_SCOPE_239_RAW_H

#include <stdint.h>

enum {
    SCOPE_RAW_PREFIX = 512, SCOPE_RAW_LIMIT = 128 * 1024, SCOPE_RAW_CHUNK = 8192,
    SCOPE_RAW_WIDTH = 6048, SCOPE_RAW_HEIGHT = 4024,
    SCOPE_RAW_BYTES = SCOPE_RAW_WIDTH * SCOPE_RAW_HEIGHT
};

static uint32_t scope_raw_le16(const uint8_t *data) {
    return data[0] | (uint32_t)data[1] << 8u;
}

static uint32_t scope_raw_le32(const uint8_t *data) {
    return scope_raw_le16(data) | scope_raw_le16(data + 2u) << 16u;
}

static int scope_raw_read(void *context, int (*read_chunk)(void *, uint8_t *, uint32_t),
                          uint8_t *output, uint32_t bytes) {
    while (bytes) {
        int received = read_chunk(context, output, bytes);
        if (received <= 0 || (uint32_t)received > bytes) return 0;
        output += (uint32_t)received;
        bytes -= (uint32_t)received;
    }
    return 1;
}

static uint32_t scope_raw_field(const uint8_t *directory, uint32_t tag, uint32_t type, uint32_t count) {
    const uint8_t *found = 0;
    for (uint32_t index = 0; index < scope_raw_le16(directory); ++index) {
        const uint8_t *item = directory + 2u + 12u * index;
        if (scope_raw_le16(item) != tag) continue;
        if (found || scope_raw_le16(item + 2u) != type || scope_raw_le32(item + 4u) != count)
            return UINT32_MAX;
        found = item;
    }
    return found ? scope_raw_le32(found + 8u) : UINT32_MAX;
}

static int scope_raw_text(const uint8_t *header, uint32_t start, uint32_t tag,
                          const char *text, uint32_t length) {
    uint32_t offset = scope_raw_field(header + 8u, tag, 2u, length);
    if (offset < start || offset > SCOPE_RAW_PREFIX - length || (offset & 1u)) return 0;
    for (uint32_t index = 0; index < length; ++index)
        if (header[offset + index] != (uint8_t)text[index]) return 0;
    return 1;
}

static int scope_raw_valid(void *context, int (*read_chunk)(void *, uint8_t *, uint32_t),
                           uint32_t size, uint8_t *scratch, uint32_t capacity) {
    if (!read_chunk || !scratch || capacity < SCOPE_RAW_PREFIX ||
        size <= SCOPE_RAW_BYTES + SCOPE_RAW_LIMIT || size > 64u * 1024u * 1024u) return 0;
    if (capacity > SCOPE_RAW_CHUNK) capacity = SCOPE_RAW_CHUNK;
    uint32_t strip = size - SCOPE_RAW_BYTES;
    if ((strip & 4095u) || !scope_raw_read(context, read_chunk, scratch, SCOPE_RAW_PREFIX)) return 0;
    if (scope_raw_le32(scratch) != 0x002a4949u || scope_raw_le32(scratch + 4u) != 8u) return 0;

    const uint8_t *root = scratch + 8u;
    uint32_t root_end = 14u + 12u * scope_raw_le16(root);
    if (root_end > SCOPE_RAW_PREFIX ||
        !scope_raw_text(scratch, root_end, 0x10fu, "SONY", sizeof("SONY")) ||
        !scope_raw_text(scratch, root_end, 0x110u, "ILCE-6400", sizeof("ILCE-6400"))) return 0;
    uint32_t sub = scope_raw_field(root, 0x14au, 4u, 1u);
    uint32_t thumbnail = scope_raw_le32(scratch + root_end - 4u);
    uint32_t preview = scope_raw_field(root, 0x201u, 4u, 1u);
    uint32_t length = scope_raw_field(root, 0x202u, 4u, 1u);
    if (sub < SCOPE_RAW_PREFIX || sub > SCOPE_RAW_LIMIT - 6u || (sub & 1u) ||
        (thumbnail && (thumbnail < SCOPE_RAW_PREFIX || thumbnail > sub - 6u || (thumbnail & 1u))) ||
        preview < SCOPE_RAW_LIMIT || preview > strip || length < 4u || length > strip - preview ||
        strip - preview - length >= 4096u) return 0;

    uint32_t remaining = sub - SCOPE_RAW_PREFIX;
    while (remaining) {
        uint32_t request = remaining < capacity ? remaining : capacity;
        if (!scope_raw_read(context, read_chunk, scratch, request)) return 0;
        remaining -= request;
    }
    if (!scope_raw_read(context, read_chunk, scratch, 2u)) return 0;
    uint32_t bytes = 6u + 12u * scope_raw_le16(scratch);
    if (bytes > capacity || bytes > SCOPE_RAW_LIMIT - sub ||
        !scope_raw_read(context, read_chunk, scratch + 2u, bytes - 2u) ||
        scope_raw_le32(scratch + bytes - 4u)) return 0;

    uint32_t bits = scope_raw_field(scratch, 0x102u, 3u, 1u);
    return scope_raw_field(scratch, 0xfeu, 4u, 1u) == 0u &&
           scope_raw_field(scratch, 0x100u, 3u, 1u) == SCOPE_RAW_WIDTH &&
           scope_raw_field(scratch, 0x101u, 3u, 1u) == SCOPE_RAW_HEIGHT &&
           (bits == 12u || bits == 14u) &&
           scope_raw_field(scratch, 0x103u, 3u, 1u) == 32767u &&
           scope_raw_field(scratch, 0x106u, 3u, 1u) == 32803u &&
           scope_raw_field(scratch, 0x115u, 3u, 1u) == 1u &&
           scope_raw_field(scratch, 0x116u, 3u, 1u) == SCOPE_RAW_HEIGHT &&
           scope_raw_field(scratch, 0x111u, 4u, 1u) == strip &&
           scope_raw_field(scratch, 0x117u, 4u, 1u) == SCOPE_RAW_BYTES;
}

#endif
