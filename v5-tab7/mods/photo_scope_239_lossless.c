#include "photo_scope_239_lossless.h"

typedef struct {
    uint32_t first_code[17];
    uint16_t first_symbol[17];
    uint16_t counts[17];
    uint8_t symbols[256];
    uint16_t codes[256];
    uint8_t sizes[256];
    uint16_t count;
} Huffman;

typedef struct {
    const uint8_t *data;
    uint32_t size, position;
    uint32_t bits, available;
    int valid;
} Reader;

typedef struct {
    uint8_t *data;
    uint32_t capacity, position;
    uint32_t bits, used;
    int valid;
} Writer;

typedef struct {
    uint8_t id, horizontal, vertical, dc_table, ac_table;
    int32_t input_dc, output_dc;
} Component;

static uint32_t big_u16(const uint8_t *data) {
    return (uint32_t)data[0] << 8u | data[1];
}

static int disjoint(const void *left, uint32_t left_size,
                    const void *right, uint32_t right_size) {
    uintptr_t a = (uintptr_t)left, b = (uintptr_t)right;
    return a <= b ? b - a >= left_size : a - b >= right_size;
}

static void put_byte(Writer *writer, uint32_t value) {
    if (writer->position >= writer->capacity) {
        writer->valid = 0;
        return;
    }
    writer->data[writer->position++] = (uint8_t)value;
}

static void put_bits(Writer *writer, uint32_t value, uint32_t count) {
    for (uint32_t index = count; index; --index) {
        writer->bits = writer->bits << 1u | ((value >> (index - 1u)) & 1u);
        if (++writer->used == 8u) {
            put_byte(writer, writer->bits);
            if ((writer->bits & 255u) == 255u) put_byte(writer, 0);
            writer->used = 0;
            writer->bits = 0;
        }
    }
}

static void flush_bits(Writer *writer) {
    if (writer->used) put_bits(writer, 255u, 8u - writer->used);
}

static uint32_t get_bits(Reader *reader, uint32_t count) {
    uint32_t result = 0;
    for (uint32_t index = 0; index < count; ++index) {
        if (!reader->available) {
            if (reader->position >= reader->size) {
                reader->valid = 0;
                return 0;
            }
            reader->bits = reader->data[reader->position++];
            if (reader->bits == 255u) {
                if (reader->position >= reader->size || reader->data[reader->position++] != 0) {
                    reader->valid = 0;
                    return 0;
                }
            }
            reader->available = 8;
        }
        result = result << 1u | ((reader->bits >> --reader->available) & 1u);
    }
    return result;
}

static int build_huffman(Huffman *table, const uint8_t *data, uint32_t size,
                         uint32_t *consumed) {
    if (size < 16u) return 0;
    uint32_t symbols = 0, code = 0;
    for (uint32_t value = 0; value < 256u; ++value) table->sizes[value] = 0;
    for (uint32_t length = 1; length <= 16u; ++length) {
        uint32_t count = data[length - 1u];
        if (code + count > (1u << length) || symbols + count > 256u ||
            16u + symbols + count > size) return 0;
        table->first_code[length] = code;
        table->first_symbol[length] = (uint16_t)symbols;
        table->counts[length] = (uint16_t)count;
        for (uint32_t index = 0; index < count; ++index) {
            uint32_t value = data[16u + symbols];
            if (table->sizes[value]) return 0;
            table->symbols[symbols++] = (uint8_t)value;
            table->codes[value] = (uint16_t)code++;
            table->sizes[value] = (uint8_t)length;
        }
        code <<= 1u;
    }
    table->count = (uint16_t)symbols;
    *consumed = 16u + symbols;
    return symbols != 0;
}

static uint32_t read_symbol(Reader *reader, const Huffman *table) {
    uint32_t code = 0;
    for (uint32_t length = 1; length <= 16u; ++length) {
        code = code << 1u | get_bits(reader, 1);
        uint32_t offset = code - table->first_code[length];
        if (reader->valid && offset < table->counts[length]) {
            return table->symbols[table->first_symbol[length] + offset];
        }
    }
    reader->valid = 0;
    return 0;
}

static void write_symbol(Writer *writer, const Huffman *table, uint32_t symbol) {
    if (symbol > 255u || !table->sizes[symbol]) {
        writer->valid = 0;
        return;
    }
    put_bits(writer, table->codes[symbol], table->sizes[symbol]);
}

static int32_t extend_value(uint32_t value, uint32_t count) {
    if (!count || value >= (1u << (count - 1u))) return (int32_t)value;
    return (int32_t)value - (int32_t)((1u << count) - 1u);
}

static void rewrite_block(Reader *reader, Writer *writer, Component *component,
                          const Huffman *dc, const Huffman *ac, int keep) {
    uint32_t category = read_symbol(reader, dc);
    if (category > 11u) {
        reader->valid = 0;
        return;
    }
    component->input_dc += extend_value(get_bits(reader, category), category);
    if (component->input_dc < -2047 || component->input_dc > 2047) {
        reader->valid = 0;
        return;
    }
    if (keep) {
        int32_t difference = component->input_dc - component->output_dc;
        component->output_dc = component->input_dc;
        uint32_t magnitude = (uint32_t)(difference < 0 ? -difference : difference);
        uint32_t count = 0;
        for (uint32_t remaining = magnitude; remaining; remaining >>= 1u) ++count;
        write_symbol(writer, dc, count);
        uint32_t encoded = difference < 0 ? (uint32_t)(difference - 1) : magnitude;
        put_bits(writer, encoded, count);
    }
    uint32_t coefficient = 1;
    while (reader->valid && coefficient < 64u) {
        uint32_t symbol = read_symbol(reader, ac);
        uint32_t count = symbol & 15u, run = symbol >> 4u;
        if (count > 10u || (!count && symbol != 0 && symbol != 0xF0u)) {
            reader->valid = 0;
            return;
        }
        if (symbol == 0) {
            if (keep) write_symbol(writer, ac, symbol);
            break;
        }
        coefficient += run + 1u;
        if (coefficient > 64u) {
            reader->valid = 0;
            return;
        }
        uint32_t bits = get_bits(reader, count);
        if (keep) {
            write_symbol(writer, ac, symbol);
            put_bits(writer, bits, count);
        }
    }
}

int photo_scope_239_lossless(const uint8_t *source, uint32_t source_bytes,
                             uint32_t header_bytes, uint8_t *output,
                             uint32_t capacity, uint32_t height_alignment,
                             PhotoScope239LosslessResult *result) {
    if (!source || !output || !result || source_bytes < 16u ||
        (header_bytes != 0 && header_bytes != 0xA4u) || header_bytes >= source_bytes ||
        !disjoint(source, source_bytes, output, capacity) ||
        !disjoint(result, sizeof(*result), source, source_bytes) ||
        !disjoint(result, sizeof(*result), output, capacity)) return 0;

    Huffman tables[2][4];
    Component components[3];
    volatile uint8_t *clear_tables = (volatile uint8_t *)tables;
    for (uint32_t index = 0; index < sizeof(tables); ++index) clear_tables[index] = 0;
    volatile uint8_t *clear_components = (volatile uint8_t *)components;
    for (uint32_t index = 0; index < sizeof(components); ++index) clear_components[index] = 0;
    uint32_t component_count = 0, width = 0, height = 0, max_h = 0, max_v = 0;
    uint32_t position = header_bytes, sof_offset = 0, scan_offset = 0, restart = 0;
    while (position + 4u <= source_bytes) {
        if (source[position++] != 255u) return 0;
        uint32_t marker = source[position++];
        if (marker == 0xD8u && position == header_bytes + 2u) continue;
        uint32_t length = big_u16(source + position);
        if (length < 2u || length > source_bytes - position) return 0;
        const uint8_t *data = source + position + 2u;
        uint32_t bytes = length - 2u;
        if (marker == 0xC0u) {
            if (width || bytes < 6u || data[0] != 8u) return 0;
            height = big_u16(data + 1u);
            width = big_u16(data + 3u);
            component_count = data[5];
            if (!width || !height || (component_count != 1u && component_count != 3u) ||
                bytes != 6u + 3u * component_count) return 0;
            sof_offset = position + 3u;
            for (uint32_t index = 0; index < component_count; ++index) {
                Component *component = &components[index];
                component->id = data[6u + index * 3u];
                component->horizontal = data[7u + index * 3u] >> 4u;
                component->vertical = data[7u + index * 3u] & 15u;
                if (!component->horizontal || component->horizontal > 2u ||
                    !component->vertical || component->vertical > 2u ||
                    (component_count == 1u && (component->horizontal != 1u || component->vertical != 1u))) return 0;
                for (uint32_t previous = 0; previous < index; ++previous) {
                    if (components[previous].id == component->id) return 0;
                }
                if (component->horizontal > max_h) max_h = component->horizontal;
                if (component->vertical > max_v) max_v = component->vertical;
            }
        } else if (marker == 0xC4u) {
            uint32_t cursor = 0;
            while (cursor < bytes) {
                uint32_t selector = data[cursor++], consumed = 0;
                if ((selector >> 4u) > 1u || (selector & 15u) > 3u ||
                    !build_huffman(&tables[selector >> 4u][selector & 15u],
                                   data + cursor, bytes - cursor, &consumed)) return 0;
                cursor += consumed;
            }
        } else if (marker == 0xDDu) {
            if (bytes != 2u) return 0;
            restart = big_u16(data);
        } else if (marker == 0xDAu) {
            if (!width || bytes != 4u + 2u * component_count || data[0] != component_count ||
                data[bytes - 3u] != 0 || data[bytes - 2u] != 63u || data[bytes - 1u] != 0) return 0;
            for (uint32_t index = 0; index < component_count; ++index) {
                if (data[1u + 2u * index] != components[index].id) return 0;
                uint32_t selector = data[2u + 2u * index];
                components[index].dc_table = (uint8_t)(selector >> 4u);
                components[index].ac_table = (uint8_t)(selector & 15u);
                if (components[index].dc_table > 3u || components[index].ac_table > 3u ||
                    !tables[0][components[index].dc_table].count ||
                    !tables[1][components[index].ac_table].count) return 0;
            }
            scan_offset = position + length;
            break;
        } else if (marker != 0xDBu && marker != 0xFEu && (marker < 0xE0u || marker > 0xEFu)) {
            return 0;
        }
        position += length;
    }
    PhotoScope239Rect crop;
    PhotoScope239Alignment alignment = {1u, height_alignment, 1u, max_v * 8u};
    if (!scan_offset || !photo_scope_239_crop(width, height, &alignment, &crop) ||
        crop.x || crop.width != width || crop.height >= height || scan_offset > capacity) return 0;

    for (uint32_t index = 0; index < scan_offset; ++index) output[index] = source[index];
    output[sof_offset] = (uint8_t)(crop.height >> 8u);
    output[sof_offset + 1u] = (uint8_t)crop.height;
    Reader reader = {source, source_bytes, scan_offset, 0, 0, 1};
    Writer writer = {output, capacity, scan_offset, 0, 0, 1};
    uint32_t horizontal_shift = max_h == 2u ? 4u : 3u;
    uint32_t vertical_shift = max_v == 2u ? 4u : 3u;
    uint32_t columns = (width + max_h * 8u - 1u) >> horizontal_shift;
    uint32_t rows = (height + max_v * 8u - 1u) >> vertical_shift;
    uint32_t first_row = crop.y >> vertical_shift;
    uint32_t kept_rows = (crop.height + max_v * 8u - 1u) >> vertical_shift;
    uint32_t input_interval = 0, output_interval = 0, input_rst = 0, output_rst = 0;
    for (uint32_t row = 0; row < rows; ++row) {
        int keep = row >= first_row && row < first_row + kept_rows;
        for (uint32_t column = 0; column < columns; ++column) {
            if (restart && input_interval == restart) {
                reader.available = 0;
                if (reader.position + 2u > source_bytes || source[reader.position++] != 255u ||
                    source[reader.position++] != 0xD0u + (input_rst++ & 7u)) return 0;
                for (uint32_t index = 0; index < component_count; ++index) components[index].input_dc = 0;
                input_interval = 0;
            }
            if (keep && restart && output_interval == restart) {
                flush_bits(&writer);
                put_byte(&writer, 255u);
                put_byte(&writer, 0xD0u + (output_rst++ & 7u));
                for (uint32_t index = 0; index < component_count; ++index) components[index].output_dc = 0;
                output_interval = 0;
            }
            for (uint32_t index = 0; index < component_count; ++index) {
                Component *component = &components[index];
                uint32_t blocks = (uint32_t)component->horizontal * component->vertical;
                for (uint32_t block = 0; block < blocks; ++block) {
                    rewrite_block(&reader, &writer, component,
                                  &tables[0][component->dc_table], &tables[1][component->ac_table], keep);
                    if (!reader.valid || !writer.valid) return 0;
                }
            }
            ++input_interval;
            if (keep) ++output_interval;
        }
    }
    if (reader.position + 2u > source_bytes || source[reader.position] != 255u ||
        source[reader.position + 1u] != 0xD9u) return 0;
    flush_bits(&writer);
    put_byte(&writer, 255u);
    put_byte(&writer, 0xD9u);
    if (!writer.valid) return 0;
    PhotoScope239LosslessResult completed = {writer.position, width, height, crop};
    *result = completed;
    return 1;
}
