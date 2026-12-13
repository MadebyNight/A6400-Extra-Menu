#include "../../v5-tab7/mods/photo_scope_239_lossless.h"

static __typeof__(photo_scope_239_lossless) preview_lossless __attribute__((unused));
static __typeof__(photo_scope_239_lossless_prepare) preview_prepare __attribute__((unused));
static __typeof__(photo_scope_239_prepare_with_workspace) preview_prepare_with_workspace __attribute__((unused));
static __typeof__(photo_scope_239_lossless_commit) preview_commit __attribute__((unused));
static __attribute__((unused)) uint32_t photo_scope_239_stream_bytes(void);
static __attribute__((unused)) int photo_scope_239_stream(
    void *, uint32_t, uint32_t, int (*)(void *, uint8_t *, uint32_t),
    int (*)(void *, const uint8_t *, uint32_t), void *);

#define photo_scope_239_lossless preview_lossless
#define photo_scope_239_lossless_prepare preview_prepare
#define photo_scope_239_prepare_with_workspace preview_prepare_with_workspace
#define photo_scope_239_lossless_commit preview_commit
#include "photo_scope_239_stream.c"
#undef photo_scope_239_lossless
#undef photo_scope_239_lossless_prepare
#undef photo_scope_239_prepare_with_workspace
#undef photo_scope_239_lossless_commit

enum { PREVIEW_WIDTH = WIDTH / 16, PREVIEW_HEIGHT = HEIGHT / 16 };

typedef int (*PreviewRow)(void *, uint32_t, const uint16_t *);

typedef struct {
    Stream stream;
    uint16_t runs[2][2048];
    int16_t previous[PREVIEW_WIDTH][3];
    uint16_t pixels[PREVIEW_WIDTH];
    int32_t predictors[3];
    uint8_t steps[2];
} Preview;

_Static_assert(sizeof(Preview) <= 60u * 1024u, "Preview scratch exceeded budget");
_Static_assert(WIDTH == 375 * 16 && HEIGHT == 157 * 16, "Unexpected preview dimensions");

static int preview_exif(const uint8_t *data, uint32_t bytes) {
    if (bytes < 24u || !matches(data, "Exif\0\0II*\0", 10u)) return 0;
    const uint8_t *tiff = data + 6u;
    bytes -= 6u;
    uint32_t root = little32(tiff + 4u), orientation, details, width, height, color;
    return field(tiff, bytes, root, 0x112u, 3, 1, &orientation) && orientation == 1u &&
           field(tiff, bytes, root, 0x8769u, 4, 1, &details) &&
           field(tiff, bytes, details, 0xa001u, 3, 1, &color) && color == 1u &&
           field(tiff, bytes, details, 0xa002u, 4, 1, &width) && width == WIDTH &&
           field(tiff, bytes, details, 0xa003u, 4, 1, &height) && height == HEIGHT;
}

static int complete_tables(const uint8_t *data, uint32_t bytes) {
    while (bytes) {
        if (bytes < 17u) return 0;
        uint32_t length = 17u;
        for (uint32_t index = 1; index <= 16u; ++index) length += data[index];
        if (length > bytes) return 0;
        data += length;
        bytes -= length;
    }
    return 1;
}

static int preview_header(Preview *preview) {
    Stream *stream = &preview->stream;
    const uint8_t *start = peek(stream, 2);
    if (!start || big_u16(start) != 0xffd8u) return 0;
    stream->reader.position += 2u;
    uint32_t tables = 0;
    int frame = 0, exif = 0;
    preview->steps[0] = preview->steps[1] = 0;
    for (;;) {
        const uint8_t *header = peek(stream, 4);
        if (!header || big_u16(header + 2u) <= 2u) return 0;
        uint32_t marker = big_u16(header), bytes = big_u16(header + 2u) - 2u;
        stream->reader.position += 4u;
        uint32_t prefix = bytes > 2048u ? 2048u : bytes;
        const uint8_t *data = peek(stream, prefix);
        if (!data || (prefix != bytes && marker != 0xffe1u)) return 0;
        if (marker == 0xffe0u) {
            if (cursor(stream) != 6u || bytes != 14u || !matches(data, "JFIF\0", 5u) || data[12] || data[13])
                return 0;
        } else if (marker == 0xffe1u) {
            if (exif || frame || tables || preview->steps[0] || preview->steps[1] || !preview_exif(data, prefix))
                return 0;
            exif = 1;
        } else if (marker == 0xffdbu) {
            for (uint32_t offset = 0; offset < bytes; offset += 65u) {
                uint32_t selector = data[offset];
                if (bytes - offset < 65u || selector > 1u || preview->steps[selector]) return 0;
                for (uint32_t index = 1; index <= 64u; ++index) if (!data[offset + index]) return 0;
                preview->steps[selector] = data[offset + 1u];
            }
        } else if (marker == 0xffc4u) {
            if (bytes > 4u * (17u + 256u) - tables || !complete_tables(data, bytes)) return 0;
            for (uint32_t index = 0; index < bytes; ++index) stream->output[tables++] = data[index];
        } else if (marker == 0xffc0u) {
            if (frame || bytes != 15u || data[0] != 8u || big_u16(data + 1u) != HEIGHT ||
                big_u16(data + 3u) != WIDTH || !matches(data + 5u, "\x03\x01\x21\0\x02\x11\x01\x03\x11\x01", 10u))
                return 0;
            frame = 1;
        } else if (marker == 0xffdau) {
            if (!frame || !preview->steps[0] || !preview->steps[1] || bytes != 10u ||
                !matches(data, "\x03\x01\0\x02\x11\x03\x11\0\x3f\0", 10u) ||
                !read_tables(stream, stream->output, tables)) return 0;
            stream->reader.position += bytes;
            for (uint32_t index = 0; index < 2u; ++index)
                build_ac_runs(&stream->tables[1][index], preview->runs[index]);
            return 1;
        } else return 0;
        if (!advance(stream, bytes, 0)) return 0;
    }
}

static uint32_t channel_q17(int32_t value) {
    if (value <= 0) return 0;
    if (value >= 255 * 131072) return 15u;
    uint32_t rounded = ((uint32_t)value + 65536u) >> 17u;
    return (rounded + 8u) / 17u;
}

static uint16_t preview_pixel(int32_t luma, int32_t blue_delta, int32_t red_delta) {
    int32_t base = (4096 + luma) * 4096;
    uint32_t red = channel_q17(base + 5743 * red_delta);
    uint32_t green = channel_q17(base - 1410 * blue_delta - 2925 * red_delta);
    uint32_t blue = channel_q17(base + 7258 * blue_delta);
#if defined(PHOTO_SCOPE_239_PREVIEW_ARGB) && PHOTO_SCOPE_239_PREVIEW_ARGB
    return (uint16_t)(0xf000u | red << 8u | green << 4u | blue);
#else
    return (uint16_t)(red << 12u | green << 8u | blue << 4u | 15u);
#endif
}

static int preview_mcu(Preview *preview, uint32_t column, int second) {
    Stream *stream = &preview->stream;
    Reader *reader = &stream->reader;
    uint32_t left = stream->size - cursor(stream);
    if (left < 2u || !peek(stream, left < MCU_BOUND ? left : MCU_BOUND)) return 0;
    int32_t samples[3] = {0, 0, 0};
    for (uint32_t block = 0; block < 4u; ++block) {
        uint32_t component = block < 2u ? 0u : block - 1u;
        uint32_t table = component != 0u;
        uint32_t count = read_symbol(reader, &stream->tables[0][table]);
        int32_t dc = preview->predictors[component] + extend_value(get_bits(reader, count), count);
        if (!reader->valid || !valid_main_dc(dc, preview->steps[table])) return 0;
        preview->predictors[component] = dc;
        samples[component] += dc * preview->steps[table];
        scan_ac_block(reader, &stream->tables[1][table], preview->runs[table]);
        if (!reader->valid) return 0;
    }
    int16_t *previous = preview->previous[column];
    if (second) {
        preview->pixels[column] = preview_pixel(previous[0] + samples[0], 2 * (previous[1] + samples[1]),
                                                 2 * (previous[2] + samples[2]));
    } else {
        for (uint32_t index = 0; index < 3u; ++index) previous[index] = (int16_t)samples[index];
    }
    return 1;
}

__attribute__((visibility("default"))) uint32_t photo_scope_239_preview_bytes(void) {
    return sizeof(Preview);
}

__attribute__((visibility("default"))) int photo_scope_239_preview(
    void *scratch, uint32_t capacity, uint32_t size, ReadChunk read, PreviewRow row, void *context) {
    if (!scratch || capacity < sizeof(Preview) || (uintptr_t)scratch % _Alignof(Preview) ||
        size < 4u || size > MAX_FILE || !read || !row) return 0;
    Preview *preview = scratch;
    Stream *stream = &preview->stream;
    stream->reader.data = stream->input;
    stream->reader.position = stream->reader.size = 0;
    stream->reader.bits = stream->reader.available = stream->reader.consumed = 0;
    stream->reader.valid = 1;
    stream->fetched = 0;
    stream->size = size;
    stream->read = read;
    stream->context = context;
    if (!preview_header(preview)) return 0;
    for (uint32_t index = 0; index < 3u; ++index) preview->predictors[index] = 0;
    for (uint32_t line = 0; line < PREVIEW_HEIGHT; ++line) {
        for (uint32_t half = 0; half < 2u; ++half)
            for (uint32_t column = 0; column < PREVIEW_WIDTH; ++column)
                if (!preview_mcu(preview, column, half)) return 0;
        if (line + 1u == PREVIEW_HEIGHT && !valid_main_end(stream, stream->size)) return 0;
        if (row(context, line, preview->pixels) != 1) return 0;
    }
    return 1;
}
