#include "../../v5-tab7/mods/photo_scope_239_lossless.c"

enum { WINDOW = 8192, MCU_BOUND = 2048, MAX_FILE = 64 * 1024 * 1024, WIDTH = 6000, HEIGHT = 2512 };

typedef int (*ReadChunk)(void *, uint8_t *, uint32_t);
typedef int (*WriteChunk)(void *, const uint8_t *, uint32_t);

typedef struct {
    uint8_t input[WINDOW], output[WINDOW];
    Huffman tables[2][2];
    Reader reader;
    Writer writer;
    uint32_t fetched, written, size, main_end, preview_start, preview_end;
    ReadChunk read;
    WriteChunk write;
    void *context;
} Stream;

_Static_assert(sizeof(Stream) <= 28u * 1024u, "Streaming scratch exceeded budget");
_Static_assert(MCU_BOUND >= 4u * 64u * 27u / 8u * 2u + 16u, "Insufficient worst-case MCU space");

static uint32_t little16(const uint8_t *data) {
    return data[0] | (uint32_t)data[1] << 8u;
}

static uint32_t little32(const uint8_t *data) {
    return little16(data) | little16(data + 2u) << 16u;
}

static int matches(const uint8_t *data, const char *expected, uint32_t length) {
    for (uint32_t index = 0; index < length; ++index)
        if (data[index] != (uint8_t)expected[index]) return 0;
    return 1;
}

static uint32_t cursor(const Stream *stream) {
    return stream->fetched - (stream->reader.size - stream->reader.position);
}

static const uint8_t *peek(Stream *stream, uint32_t length) {
    Reader *reader = &stream->reader;
    uint32_t left = reader->size - reader->position;
    if (length > WINDOW || length > stream->size - cursor(stream)) return 0;
    if (left < length) {
        for (uint32_t index = 0; index < left; ++index)
            stream->input[index] = reader->data[reader->position + index];
        reader->position = 0;
        reader->size = left;
        while (reader->size < length) {
            uint32_t request = stream->size - stream->fetched;
            if (request > WINDOW - reader->size) request = WINDOW - reader->size;
            int received = stream->read(stream->context, stream->input + reader->size, request);
            if (received <= 0 || (uint32_t)received > request) return 0;
            stream->fetched += (uint32_t)received;
            reader->size += (uint32_t)received;
        }
    }
    return reader->data + reader->position;
}

static int advance(Stream *stream, uint32_t length, int zeros) {
    while (length) {
        uint32_t count = length > WINDOW ? WINDOW : length;
        const uint8_t *data = peek(stream, count);
        if (!data) return 0;
        if (zeros) {
            for (uint32_t index = 0; index < count; ++index)
                if (data[index]) return 0;
        }
        stream->reader.position += count;
        length -= count;
    }
    return 1;
}

static int drain(Stream *stream) {
    uint32_t count = stream->writer.position;
    if (count > stream->size - stream->written) return 0;
    if (count && stream->write(stream->context, stream->output, count) != (int)count) return 0;
    stream->writer.position = 0;
    stream->written += count;
    return 1;
}

static int field(const uint8_t *tiff, uint32_t bytes, uint32_t offset,
                 uint32_t tag, uint32_t type, uint32_t count, uint32_t *value) {
    if (bytes < 2u || offset < 8u || offset > bytes - 2u) return 0;
    uint32_t entries = little16(tiff + offset);
    if (entries * 12u > bytes - offset - 2u) return 0;
    int found = 0;
    for (uint32_t index = 0; index < entries; ++index) {
        const uint8_t *item = tiff + offset + 2u + 12u * index;
        if (little16(item) != tag) continue;
        if (found || little16(item + 2u) != type || little32(item + 4u) != count) return 0;
        *value = type == 3u ? little16(item + 8u) : little32(item + 8u);
        found = 1;
    }
    return found;
}

static int supported_exif(const uint8_t *data, uint32_t bytes, uint32_t *height) {
    if (bytes < 24u || !matches(data, "Exif\0\0II*\0", 10u)) return 0;
    const uint8_t *tiff = data + 6u;
    bytes -= 6u;
    uint32_t offset = little32(tiff + 4u), model, orientation, details, width, color;
    return field(tiff, bytes, offset, 0x110u, 2, 10, &model) && model <= bytes - 10u &&
           matches(tiff + model, "ILCE-6400\0", 10u) &&
           field(tiff, bytes, offset, 0x112u, 3, 1, &orientation) && orientation == 1u &&
           field(tiff, bytes, offset, 0x8769u, 4, 1, &details) &&
           field(tiff, bytes, details, 0xa001u, 3, 1, &color) && color == 1u &&
           field(tiff, bytes, details, 0xa002u, 4, 1, &width) && width == WIDTH &&
           field(tiff, bytes, details, 0xa003u, 4, 1, height) && (*height == 3376u || *height == 4000u);
}

static int read_mpf(Stream *stream, const uint8_t *data, uint32_t bytes) {
    if (bytes < 86u || !matches(data, "MPF\0II*\0", 8u)) return 0;
    uint32_t base = cursor(stream) + 4u, count, offset;
    const uint8_t *tiff = data + 4u;
    uint32_t directory = little32(tiff + 4u);
    if (!field(tiff, bytes - 4u, directory, 0xb001u, 4, 1, &count) || count != 2u ||
        !field(tiff, bytes - 4u, directory, 0xb002u, 7, 32, &offset) || offset > bytes - 36u) return 0;
    const uint8_t *entries = tiff + offset;
    uint32_t preview = little32(entries + 24u), length = little32(entries + 20u);
    if (little32(entries + 8u) || preview > stream->size - base || length < 4u ||
        length > stream->size - base - preview) return 0;
    stream->main_end = little32(entries + 4u);
    stream->preview_start = base + preview;
    stream->preview_end = stream->preview_start + length;
    return stream->main_end <= stream->preview_start;
}

static int read_tables(Stream *stream, const uint8_t *data, uint32_t bytes) {
    uint32_t seen = 0;
    while (bytes) {
        uint32_t selector = *data++, consumed;
        --bytes;
        if (selector & ~0x11u) return 0;
        uint32_t kind = selector >> 4u, number = selector & 1u;
        uint32_t mask = 1u << (2u * kind + number);
        Huffman *table = &stream->tables[kind][number];
        if ((seen & mask) || !build_huffman(table, data, bytes, &consumed)) return 0;
        for (uint32_t index = 0; index < table->count; ++index) {
            uint32_t symbol = table->symbols[index];
            if (table->codes[symbol] == (1u << table->sizes[symbol]) - 1u) return 0;
            if (!kind && symbol > 11u) return 0;
            if (kind && ((symbol & 15u) > 10u || (!(symbol & 15u) && symbol && symbol != 0xf0u))) return 0;
        }
        seen |= mask;
        data += consumed;
        bytes -= consumed;
    }
    return seen == 15u;
}

static int read_header(Stream *stream, uint32_t *height, uint8_t steps[2]) {
    const uint8_t *start = peek(stream, 2);
    if (!start || big_u16(start) != 0xffd8u) return 0;
    stream->reader.position += 2u;
    put_byte(&stream->writer, 255u);
    put_byte(&stream->writer, 216u);
    const uint8_t markers[] = {0xe1u, 0xe1u, 0xe2u, 0xdbu, 0xc4u, 0xc0u, 0xdau};
    for (uint32_t index = 0; index < sizeof(markers); ++index) {
        const uint8_t *header = peek(stream, 4);
        if (!header || header[0] != 255u || header[1] != markers[index] || big_u16(header + 2u) < 2u) return 0;
        uint32_t bytes = big_u16(header + 2u) - 2u;
        stream->reader.position += 4u;
        uint32_t prefix = bytes > 2048u ? 2048u : bytes;
        const uint8_t *data = peek(stream, prefix);
        if (!data) return 0;
        if (index == 0u) {
            if (!supported_exif(data, prefix, height)) return 0;
        } else if (index == 1u) {
            if (prefix < 29u || !matches(data, "http://ns.adobe.com/xap/1.0/\0", 29u)) return 0;
        } else if (index == 2u) {
            if (!read_mpf(stream, data, prefix)) return 0;
        } else {
            if (bytes != prefix) return 0;
            if (index == 3u) {
                if (bytes != 130u || data[0] != 0u || data[65] != 1u) return 0;
                for (uint32_t entry = 1; entry < bytes; ++entry) if (!data[entry]) return 0;
                steps[0] = data[1];
                steps[1] = data[66];
            } else if (index == 4u) {
                if (!read_tables(stream, data, bytes)) return 0;
            } else if (index == 5u) {
                if (bytes != 15u || data[0] != 8u || big_u16(data + 1u) != *height ||
                    !matches(data + 3u, "\x17\x70\x03\x01\x21\0\x02\x11\x01\x03\x11\x01", 12u)) return 0;
            } else if (bytes != 10u || !matches(data, "\x03\x01\0\x02\x11\x03\x11\0\x3f\0", 10u)) return 0;
            put_byte(&stream->writer, 255u);
            put_byte(&stream->writer, markers[index]);
            put_byte(&stream->writer, (bytes + 2u) >> 8u);
            put_byte(&stream->writer, (bytes + 2u) & 255u);
            for (uint32_t byte = 0; byte < bytes; ++byte) put_byte(&stream->writer, data[byte]);
            if (index == 5u) {
                stream->output[stream->writer.position - 14u] = HEIGHT >> 8u;
                stream->output[stream->writer.position - 13u] = HEIGHT & 255u;
            }
        }
        if (!advance(stream, bytes, 0)) return 0;
    }
    return stream->writer.valid && cursor(stream) + 2u < stream->main_end;
}

static int valid_main_dc(int32_t dc, uint8_t step) {
    int32_t value = dc * step;
    return value >= -2047 && value <= 2047;
}

static int valid_main_end(Stream *stream, uint32_t limit) {
    uint32_t padding = stream->reader.available;
    if (padding >= 8u || cursor(stream) + 2u != limit) return 0;
    uint32_t mask = (1u << padding) - 1u;
    const uint8_t *end = peek(stream, 2);
    return (stream->reader.bits & mask) == mask && end && big_u16(end) == 0xffd9u;
}

static int scan_rows(Stream *stream, uint32_t height, const uint8_t steps[2]) {
    Reader *reader = &stream->reader;
    Writer *writer = &stream->writer;
    Component components[3];
    for (uint32_t index = 0; index < 3u; ++index)
        components[index].input_dc = components[index].output_dc = 0;
    uint32_t first = (height - HEIGHT) / 16u;
    for (uint32_t row = 0; row < height / 8u; ++row) {
        int keep = row >= first && row < first + HEIGHT / 8u;
        for (uint32_t column = 0; column < WIDTH / 16u; ++column) {
            uint32_t position = cursor(stream);
            if (position > stream->main_end - 2u) return 0;
            uint32_t left = stream->main_end - position;
            if (!peek(stream, left < MCU_BOUND ? left : MCU_BOUND)) return 0;
            if (WINDOW - writer->position < MCU_BOUND && !drain(stream)) return 0;
            Reader copy_start = *reader;
            for (uint32_t block = 0; block < 4u; ++block) {
                uint32_t component = block < 2u ? 0u : block - 1u;
                uint32_t table = component != 0u;
                rewrite_block(reader, writer, &components[component], &stream->tables[0][table],
                              &stream->tables[1][table], keep, &copy_start, 0);
                if (!reader->valid || !writer->valid || !valid_main_dc(components[component].input_dc, steps[table]))
                    return 0;
            }
            if (keep) {
                copy_scan_bits(writer, &copy_start, reader->consumed);
                if (!copy_start.valid || !writer->valid) return 0;
            }
        }
    }
    if (!valid_main_end(stream, stream->main_end)) return 0;
    reader->position += 2u;
    flush_bits(writer);
    put_byte(writer, 255u);
    put_byte(writer, 217u);
    return writer->valid;
}

static int check_tail(Stream *stream) {
    if (!advance(stream, stream->preview_start - stream->main_end, 1)) return 0;
    const uint8_t *start = peek(stream, 2);
    if (!start || big_u16(start) != 0xffd8u ||
        !advance(stream, stream->preview_end - stream->preview_start - 2u, 0)) return 0;
    const uint8_t *end = peek(stream, 2);
    if (!end || big_u16(end) != 0xffd9u) return 0;
    stream->reader.position += 2u;
    return advance(stream, stream->size - stream->preview_end, 1);
}

__attribute__((visibility("default"))) uint32_t photo_scope_239_stream_bytes(void) {
    return sizeof(Stream);
}

__attribute__((visibility("default"))) int photo_scope_239_stream(
    void *workspace, uint32_t capacity, uint32_t size, ReadChunk read, WriteChunk write, void *context) {
    if (!workspace || capacity < sizeof(Stream) || (uintptr_t)workspace % _Alignof(Stream) ||
        size > MAX_FILE || size < 4u || !read || !write) return -1;
    Stream *stream = workspace;
    stream->reader.data = stream->input;
    stream->reader.position = stream->reader.size = 0;
    stream->reader.bits = stream->reader.available = stream->reader.consumed = 0;
    stream->reader.valid = 1;
    stream->writer.data = stream->output;
    stream->writer.capacity = WINDOW;
    stream->writer.bits = stream->writer.used = stream->writer.position = 0;
    stream->writer.valid = 1;
    stream->writer.plan = 0;
    stream->fetched = stream->written = 0;
    stream->size = size;
    stream->read = read;
    stream->write = write;
    stream->context = context;
    uint32_t height = 0;
    uint8_t steps[2];
    if (!read_header(stream, &height, steps)) return -2;
    if (!scan_rows(stream, height, steps)) return -3;
    if (!check_tail(stream) || !drain(stream)) return -4;
    return (int)stream->written;
}
