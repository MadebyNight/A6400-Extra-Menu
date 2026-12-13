#include "photo_scope_239_stream.c"

enum {
    TIFF_START = 12, PREFIX_BYTES = 2054, TAIL_BYTES = 24 * 1024,
    DIRECTORY_BYTES = 768, METADATA_BYTES = 1536,
    THUMB_WIDTH = 160, THUMB_HEIGHT = 67
};

typedef struct {
    Stream stream;
    uint8_t prefix[PREFIX_BYTES], tail[TAIL_BYTES], metadata[TIFF_START + METADATA_BYTES];
    int16_t previous[THUMB_WIDTH / 4][64], current[64], coefficients[64];
    uint32_t tiff_bytes, header_bytes, thumbnail_bytes, written;
    ReadChunk read;
    WriteChunk write;
    void *context;
} Picture;

_Static_assert(sizeof(Picture) <= 60u * 1024u, "Picture scratch exceeded budget");

static const uint8_t *tiff_span(const Picture *picture, uint32_t offset, uint32_t bytes) {
    if (offset < 8u || offset > picture->tiff_bytes || bytes > picture->tiff_bytes - offset) return 0;
    uint32_t tail = picture->tiff_bytes > TAIL_BYTES ? picture->tiff_bytes - TAIL_BYTES : 0u;
    if (offset >= tail) return picture->tail + (offset - tail);
    if (offset + bytes <= PREFIX_BYTES - TIFF_START) return picture->prefix + TIFF_START + offset;
    return 0;
}

static const uint8_t *directory_at(Picture *picture, uint32_t offset) {
    const uint8_t *count = tiff_span(picture, offset, 2);
    return count ? tiff_span(picture, offset, 6u + 12u * little16(count)) : 0;
}

static const uint8_t *entry_at(const uint8_t *directory, uint32_t tag) {
    const uint8_t *found = 0;
    for (uint32_t index = 0; index < little16(directory); ++index) {
        const uint8_t *item = directory + 2u + index * 12u;
        if (little16(item) != tag) continue;
        if (found) return 0;
        found = item;
    }
    return found;
}

static int scalar(const uint8_t *directory, uint32_t tag, uint32_t type, uint32_t *value) {
    const uint8_t *item = entry_at(directory, tag);
    if (!item || little16(item + 2u) != type || little32(item + 4u) != 1u) return 0;
    *value = type == 3u ? little16(item + 8u) : little32(item + 8u);
    return 1;
}

static const uint8_t zigzag[64] = {
     0,  1,  8, 16,  9,  2,  3, 10, 17, 24, 32, 25, 18, 11,  4,  5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13,  6,  7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63
};

static const int16_t vertical_basis_q12[8][8] = {
    {1448,  2009,  1892,  1703,  1448,  1138,   784,   400},
    {1448,  1703,   784,  -400, -1448, -2009, -1892, -1138},
    {1448,  1138,  -784, -2009, -1448,   400,  1892,  1703},
    {1448,   400, -1892, -1138,  1448,  1703,  -784, -2009},
    {1448,  -400, -1892,  1138,  1448, -1703,  -784,  2009},
    {1448, -1138,  -784,  2009, -1448,  -400,  1892, -1703},
    {1448, -1703,   784,   400, -1448,  2009, -1892,  1138},
    {1448, -2009,  1892, -1703,  1448, -1138,   784,  -400}
};

static int decode_vertical(Picture *picture, Reader *reader, int32_t *predictor,
                           uint32_t table, const uint8_t *steps) {
    int16_t *coefficients = picture->coefficients;
    uint32_t category = read_symbol(reader, &picture->stream.tables[0][table]);
    *predictor += extend_value(get_bits(reader, category), category);
    int32_t value = *predictor * steps[0];
    if (!reader->valid || value < -2047 || value > 2047) return 0;
    coefficients[0] = (int16_t)value;
    for (uint32_t index = 1; index < 64u; ++index) coefficients[index] = 0;
    for (uint32_t index = 1; index < 64u; ++index) {
        uint32_t symbol = read_symbol(reader, &picture->stream.tables[1][table]);
        if (!symbol) break;
        index += symbol >> 4u;
        if (index >= 64u) return 0;
        uint32_t count = symbol & 15u;
        value = extend_value(get_bits(reader, count), count) * steps[index];
        if (value < -2047 || value > 2047) return 0;
        coefficients[zigzag[index]] = (int16_t)value;
    }
    if (!reader->valid) return 0;
    for (uint32_t row = 0; row < 8u; ++row) {
        for (uint32_t column = 0; column < 8u; ++column) {
            int32_t sum = 0;
            for (uint32_t freq = 0; freq < 8u; ++freq)
                sum += vertical_basis_q12[row][freq] * coefficients[freq * 8u + column];
            picture->current[row * 8u + column] = (int16_t)((sum + 512) >> 10);
        }
    }
    return 1;
}

static int32_t requantize_q14(int32_t value, uint32_t step) {
    uint32_t magnitude = ((uint32_t)(value < 0 ? -value : value) + (step << 13u)) >> 14u;
    uint32_t result = 0;
    for (uint32_t bit = 32768u; bit; bit >>= 1u) {
        uint32_t weight = bit * step;
        if (weight <= magnitude) {
            magnitude -= weight;
            result |= bit;
        }
    }
    return value < 0 ? -(int32_t)result : (int32_t)result;
}

static int encode_vertical(Picture *picture, Writer *writer, int32_t *predictor, uint32_t table,
                           const uint8_t *steps, const int16_t *previous, uint32_t shift, uint32_t rows) {
    const Huffman *ac = &picture->stream.tables[1][table];
    uint32_t zeros = 0;
    for (uint32_t index = 0; index < 64u; ++index) {
        uint32_t freq = zigzag[index] / 8u, column = zigzag[index] % 8u;
        int32_t sum = 0;
        for (uint32_t row = 0; row < 8u; ++row) {
            uint32_t source = shift + (row < rows ? row : rows - 1u);
            const int16_t *samples = source < 8u ? previous : picture->current;
            sum += vertical_basis_q12[row][freq] * samples[(source % 8u) * 8u + column];
        }
        int32_t value = requantize_q14(sum, steps[index]);
        if (!index) {
            int32_t dc = value;
            value -= *predictor;
            *predictor = dc;
        } else if (!value) {
            ++zeros;
            continue;
        }
        while (zeros >= 16u) {
            write_symbol(writer, ac, 0xf0u);
            zeros -= 16u;
        }
        uint32_t magnitude = (uint32_t)(value < 0 ? -value : value), count = 0;
        for (uint32_t remaining = magnitude; remaining; remaining >>= 1u) ++count;
        if (count > (index ? 10u : 11u)) return 0;
        write_symbol(writer, index ? ac : &picture->stream.tables[0][table], zeros * 16u + count);
        put_bits(writer, value < 0 ? (uint32_t)(value - 1) : magnitude, count);
        zeros = 0;
    }
    if (zeros) write_symbol(writer, ac, 0);
    return writer->valid;
}

static uint32_t crop_thumbnail(Picture *picture, const uint8_t *jpeg, uint32_t bytes, uint32_t height) {
    if (bytes < 4u || big_u16(jpeg) != 0xffd8u) return 0;
    Stream *stream = &picture->stream;
    uint32_t position = 2, tables = 0, source_height = 0;
    uint32_t quantizers[2] = {0, 0}, height_field = 0;
    while (position + 4u <= bytes) {
        uint32_t marker = big_u16(jpeg + position), length = big_u16(jpeg + position + 2u);
        if (length < 2u || length > bytes - position - 2u) return 0;
        const uint8_t *data = jpeg + position + 4u;
        uint32_t count = length - 2u;
        position += length + 2u;
        if (marker == 0xffdbu) {
            while (count) {
                if (count < 65u || data[0] > 1u || quantizers[data[0]]) return 0;
                quantizers[data[0]] = (uint32_t)(data + 1u - jpeg);
                for (uint32_t index = 1; index <= 64u; ++index) if (!data[index]) return 0;
                data += 65u;
                count -= 65u;
            }
        } else if (marker == 0xffc4u) {
            if (!count || count > sizeof(picture->prefix) - tables) return 0;
            for (uint32_t index = 0; index < count; ++index) picture->prefix[tables++] = data[index];
        } else if (marker == 0xffc0u) {
            if (height_field || count != 15u || data[0] != 8u || big_u16(data + 3u) != THUMB_WIDTH ||
                !matches(data + 5u, "\x03\x01\x21\0\x02\x11\x01\x03\x11\x01", 10u)) return 0;
            height_field = (uint32_t)(data + 1u - jpeg);
            source_height = big_u16(data + 1u);
            if (source_height != 120u && source_height != (height == 3376u ? 90u : 107u)) return 0;
        } else if (marker == 0xffdau) {
            if (!height_field || !quantizers[0] || !quantizers[1] || count != 10u ||
                !matches(data, "\x03\x01\0\x02\x11\x03\x11\0\x3f\0", 10u) ||
                !read_tables(stream, picture->prefix, tables)) return 0;
            break;
        } else if (marker != 0xffe0u || position != 20u || count != 14u ||
                   !matches(data, "JFIF\0", 5u) || data[12] || data[13]) return 0;
    }
    if (position + 4u > bytes) return 0;
    uint32_t lead = (uint32_t)(jpeg - picture->tail);
    for (uint32_t index = 0; index < position; ++index) picture->tail[index] = jpeg[index];
    Reader reader = {jpeg, bytes, position, 0, 0, 0, 1};
    Writer writer = {picture->tail, TAIL_BYTES, position, 0, 0, 1, 0};
    int32_t input_dc[3] = {0, 0, 0}, output_dc[3] = {0, 0, 0};
    uint32_t top = (source_height - THUMB_HEIGHT) / 2u;
    for (uint32_t row = 0; row < (source_height + 7u) / 8u; ++row) {
        uint32_t output_row = row <= top / 8u ? THUMB_HEIGHT : (row - top / 8u - 1u) * 8u;
        for (uint32_t block = 0; block < THUMB_WIDTH / 4u; ++block) {
            uint32_t component = block % 4u < 2u ? 0u : block % 4u - 1u;
            uint32_t table = component != 0u;
            const uint8_t *steps = picture->tail + quantizers[table];
            if (!decode_vertical(picture, &reader, &input_dc[component], table, steps)) return 0;
            int16_t *previous = picture->previous[block];
            writer.capacity = lead + reader.position;
            if (output_row < THUMB_HEIGHT &&
                !encode_vertical(picture, &writer, &output_dc[component], table, steps, previous,
                                 top % 8u, THUMB_HEIGHT - output_row)) return 0;
            for (uint32_t index = 0; index < 64u; ++index) previous[index] = picture->current[index];
        }
    }
    if (reader.available >= 8u || reader.position + 2u != bytes || big_u16(jpeg + reader.position) != 0xffd9u)
        return 0;
    writer.capacity = TAIL_BYTES;
    flush_bits(&writer);
    put_byte(&writer, 255u);
    put_byte(&writer, 217u);
    if (!writer.valid) return 0;
    picture->tail[height_field] = 0;
    picture->tail[height_field + 1u] = THUMB_HEIGHT;
    return writer.position;
}

static void prepare_thumbnail(Picture *picture, const uint8_t *root, uint32_t height) {
    uint32_t offset = little32(root + 2u + 12u * little16(root));
    const uint8_t *directory = directory_at(picture, offset);
    uint32_t compression, orientation, start, length;
    if (!directory || !scalar(directory, 0x0103u, 3, &compression) || compression != 6u ||
        !scalar(directory, 0x0112u, 3, &orientation) || orientation != 1u ||
        !scalar(directory, 0x0201u, 4, &start) || !scalar(directory, 0x0202u, 4, &length) ||
        start < offset + 6u + 12u * little16(directory)) return;
    uint32_t tail = picture->tiff_bytes > TAIL_BYTES ? picture->tiff_bytes - TAIL_BYTES : 0u;
    if (start < tail || start > picture->tiff_bytes || length > picture->tiff_bytes - start) return;
    picture->thumbnail_bytes = crop_thumbnail(picture, picture->tail + (start - tail), length, height);
}

typedef struct {
    uint8_t *tiff;
    uint32_t directory, position, payload;
} ExifWriter;

static void store16(uint8_t *target, uint32_t value) {
    target[0] = (uint8_t)value;
    target[1] = (uint8_t)(value >> 8u);
}

static void store32(uint8_t *target, uint32_t value) {
    store16(target, value);
    store16(target + 2u, value >> 16u);
}

static void begin_ifd(ExifWriter *writer) {
    writer->directory = writer->position;
    writer->position += 2u;
}

static uint8_t *append_field(ExifWriter *writer, uint32_t tag, uint32_t type, uint32_t count, uint32_t value) {
    uint8_t *item = writer->tiff + writer->position;
    store16(item, tag);
    store16(item + 2u, type);
    store32(item + 4u, count);
    store32(item + 8u, value);
    writer->position += 12u;
    uint8_t *entries = writer->tiff + writer->directory;
    store16(entries, little16(entries) + 1u);
    return item + 8u;
}

static int copy_field(Picture *picture, ExifWriter *writer, const uint8_t *directory,
                      uint32_t tag, uint32_t type, uint32_t count) {
    const uint8_t *item = entry_at(directory, tag);
    if (!item || little16(item + 2u) != type) return 0;
    uint32_t elements = little32(item + 4u);
    if (count ? elements != count : !elements || elements > 128u) return 0;
    uint32_t unit = type == 2u ? 1u : type == 3u ? 2u : type == 4u ? 4u : 8u;
    uint32_t bytes = unit * elements;
    const uint8_t *source = item + 8u;
    if (bytes > 4u) source = tiff_span(picture, little32(source), bytes);
    if (!source) return 0;
    if (type == 2u) {
        if (source[bytes - 1u]) return 0;
        for (uint32_t index = 0; index + 1u < bytes; ++index)
            if (source[index] < 32u || source[index] > 126u) return 0;
    }
    if (unit == 8u) {
        for (uint32_t index = 4u; index < bytes; index += 8u)
            if (!little32(source + index)) return 0;
    }
    if (writer->payload + bytes > METADATA_BYTES - 16u) return 0;
    uint8_t *target = append_field(writer, tag, type, elements, 0);
    if (bytes > 4u) {
        store32(target, writer->payload);
        target = writer->tiff + writer->payload;
        writer->payload += (bytes + 1u) & ~1u;
    }
    for (uint32_t index = 0; index < bytes; ++index) target[index] = source[index];
    return 1;
}

typedef struct {
    uint16_t tag;
    uint8_t type, count;
    uint32_t fixed;
} ExifField;

static const ExifField capture_fields[] = {
    {0x829a, 5, 1, 0}, {0x829d, 5, 1, 0}, {0x8822, 3, 1, 0}, {0x8827, 3, 1, 0},
    {0x8830, 3, 1, 0}, {0x8831, 4, 1, 0}, {0x8832, 4, 1, 0}, {0x8833, 4, 1, 0},
    {0x9000, 7, 4, 0x31333230u}, {0x9003, 2, 20, 0}, {0x9004, 2, 20, 0},
    {0x9010, 2, 7, 0}, {0x9011, 2, 7, 0}, {0x9012, 2, 7, 0}, {0x9101, 7, 4, 0x00030201u},
    {0x9201, 10, 1, 0}, {0x9202, 5, 1, 0}, {0x9203, 10, 1, 0}, {0x9204, 10, 1, 0}, {0x9205, 5, 1, 0},
    {0x9207, 3, 1, 0}, {0x9208, 3, 1, 0}, {0x9209, 3, 1, 0}, {0x920a, 5, 1, 0},
    {0xa000, 7, 4, 0x30303130u}, {0xa001, 3, 1, 1}, {0xa002, 4, 1, WIDTH}, {0xa003, 4, 1, HEIGHT},
    {0xa402, 3, 1, 0}, {0xa403, 3, 1, 0}, {0xa404, 5, 1, 0}, {0xa405, 3, 1, 0}, {0xa406, 3, 1, 0},
    {0xa432, 5, 4, 0}, {0xa433, 2, 0, 0}, {0xa434, 2, 0, 0}
};

static void resolution(Picture *picture, ExifWriter *writer, const uint8_t *directory) {
    uint32_t unit;
    if (!directory || !scalar(directory, 0x0128, 3, &unit) || (unit != 2u && unit != 3u)) unit = 2u;
    for (uint32_t tag = 0x011a; tag <= 0x011b; ++tag) {
        if (directory && copy_field(picture, writer, directory, tag, 5, 1)) continue;
        append_field(writer, tag, 5, 1, writer->payload);
        store32(writer->tiff + writer->payload, unit == 2u ? 72u : 28u);
        store32(writer->tiff + writer->payload + 4u, 1);
        writer->payload += 8u;
    }
    append_field(writer, 0x0128, 3, 1, unit);
}

static int build_metadata(Picture *picture) {
    _Static_assert((11u + sizeof(capture_fields) / sizeof(ExifField) + 10u) * 12u + 26u <= DIRECTORY_BYTES,
                   "EXIF directories exceed reserved space");
    uint32_t height, prefix = picture->tiff_bytes + 6u;
    if (prefix > 2048u) prefix = 2048u;
    if (!supported_exif(picture->prefix + 6u, prefix, &height)) return 0;
    const uint8_t *root = directory_at(picture, little32(picture->prefix + TIFF_START + 4u));
    uint32_t offset;
    if (!root || !scalar(root, 0x8769, 4, &offset)) return 0;
    const uint8_t *details = directory_at(picture, offset);
    if (!details) return 0;
    uint8_t *header = picture->metadata;
    for (uint32_t index = 0; index < sizeof(picture->metadata); ++index) header[index] = 0;
    for (uint32_t index = 0; index < TIFF_START + 4u; ++index) header[index] = picture->prefix[index];
    ExifWriter writer = {header + TIFF_START, 0, 8, DIRECTORY_BYTES};
    store32(writer.tiff + 4u, 8);
    begin_ifd(&writer);
    append_field(&writer, 0x0100, 4, 1, WIDTH);
    append_field(&writer, 0x0101, 4, 1, HEIGHT);
    copy_field(picture, &writer, root, 0x010f, 2, 0);
    copy_field(picture, &writer, root, 0x0110, 2, 10);
    append_field(&writer, 0x0112, 3, 1, 1);
    resolution(picture, &writer, root);
    copy_field(picture, &writer, root, 0x0132, 2, 20);
    uint32_t positioning;
    if (!scalar(root, 0x0213, 3, &positioning) || positioning != 2u) positioning = 1u;
    append_field(&writer, 0x0213, 3, 1, positioning);
    append_field(&writer, 0x8769, 4, 1, writer.position + 16u);
    uint8_t *next = writer.tiff + writer.position;
    writer.position += 4u;
    begin_ifd(&writer);
    for (uint32_t index = 0; index < sizeof(capture_fields) / sizeof(ExifField); ++index) {
        const ExifField *spec = &capture_fields[index];
        if (spec->fixed) append_field(&writer, spec->tag, spec->type, spec->count, spec->fixed);
        else copy_field(picture, &writer, details, spec->tag, spec->type, spec->count);
    }
    writer.position += 4u;
    prepare_thumbnail(picture, root, height);
    if (picture->thumbnail_bytes) {
        store32(next, writer.position);
        begin_ifd(&writer);
        append_field(&writer, 0x0100, 4, 1, THUMB_WIDTH);
        append_field(&writer, 0x0101, 4, 1, THUMB_HEIGHT);
        append_field(&writer, 0x0103, 3, 1, 6);
        append_field(&writer, 0x0112, 3, 1, 1);
        resolution(picture, &writer, 0);
        append_field(&writer, 0x0201, 4, 1, writer.payload);
        append_field(&writer, 0x0202, 4, 1, picture->thumbnail_bytes);
        append_field(&writer, 0x0213, 3, 1, positioning);
    }
    picture->header_bytes = TIFF_START + writer.payload;
    uint32_t length = picture->header_bytes + picture->thumbnail_bytes - 4u;
    header[4] = (uint8_t)(length >> 8u);
    header[5] = (uint8_t)length;
    return 1;
}

static int picture_read(void *context, uint8_t *data, uint32_t request) {
    Picture *picture = context;
    int received = picture->read(picture->context, data, request);
    if (received <= 0 || (uint32_t)received > request || picture->header_bytes) return received;
    uint32_t start = picture->stream.fetched, end = start + (uint32_t)received;
    for (uint32_t index = start; index < end && index < PREFIX_BYTES; ++index)
        picture->prefix[index] = data[index - start];
    if (end < 6u) return received;
    uint32_t limit = 4u + big_u16(picture->prefix + 4u);
    if (limit < TIFF_START + 18u || limit > picture->stream.size) return -1;
    uint32_t tail = limit > TIFF_START + TAIL_BYTES ? limit - TAIL_BYTES : TIFF_START;
    for (uint32_t index = start > tail ? start : tail; index < end && index < limit; ++index)
        picture->tail[index - tail] = data[index - start];
    if (end >= limit) {
        picture->tiff_bytes = limit - TIFF_START;
        if (!build_metadata(picture)) return -1;
    }
    return received;
}

static int send_bytes(Picture *picture, const uint8_t *data, uint32_t length) {
    if (length > picture->stream.size - picture->written) return 0;
    while (length) {
        uint32_t count = length > WINDOW ? WINDOW : length;
        if (picture->write(picture->context, data, count) != (int)count) return 0;
        picture->written += count;
        data += count;
        length -= count;
    }
    return 1;
}

static int picture_write(void *context, const uint8_t *data, uint32_t length) {
    Picture *picture = context;
    uint32_t skip = 0;
    if (!picture->written) {
        if (!picture->header_bytes || length < 2u || big_u16(data) != 0xffd8u ||
            !send_bytes(picture, picture->metadata, picture->header_bytes) ||
            !send_bytes(picture, picture->tail, picture->thumbnail_bytes)) return -1;
        skip = 2u;
    }
    return send_bytes(picture, data + skip, length - skip) ? (int)length : -1;
}

__attribute__((visibility("default"))) uint32_t photo_scope_239_picture_bytes(void) {
    return sizeof(Picture);
}

__attribute__((visibility("default"))) int photo_scope_239_picture(
    void *workspace, uint32_t capacity, uint32_t size, ReadChunk read, WriteChunk write, void *context) {
    if (!workspace || capacity < sizeof(Picture) || (uintptr_t)workspace % _Alignof(Picture) ||
        size > MAX_FILE || size < 4u || !read || !write) return -1;
    Picture *picture = workspace;
    picture->header_bytes = picture->thumbnail_bytes = picture->written = 0;
    picture->read = read;
    picture->write = write;
    picture->context = context;
    int result = photo_scope_239_stream(&picture->stream, sizeof(Stream), size, picture_read, picture_write, picture);
    return result > 0 ? (int)picture->written : result;
}
