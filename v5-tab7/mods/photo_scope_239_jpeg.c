#include "photo_scope_239_jpeg.h"

static uint32_t read_u16(const uint8_t *bytes) {
    return (uint32_t)bytes[0] | (uint32_t)bytes[1] << 8u;
}

static void write_u16(uint8_t *bytes, uint32_t value) {
    bytes[0] = (uint8_t)value;
    bytes[1] = (uint8_t)(value >> 8u);
}

static int overlaps_output(const void *input, uint32_t bytes,
                           const void *output, uint32_t output_bytes) {
    uintptr_t input_address = (uintptr_t)input;
    uintptr_t output_address = (uintptr_t)output;
    return input_address <= output_address ? output_address - input_address < bytes :
           input_address - output_address < output_bytes;
}

int photo_scope_239_prepare_jpeg(
    const uint8_t yc_descriptor[PHOTO_SCOPE_239_YC_DESCRIPTOR_BYTES],
    const uint8_t encode_parameters[PHOTO_SCOPE_239_JPEG_PARAMETER_BYTES],
    const PhotoScope239Alignment *alignment, PhotoScope239JpegPlan *plan) {
    if (!yc_descriptor || !encode_parameters || !alignment || !plan ||
        overlaps_output(yc_descriptor, PHOTO_SCOPE_239_YC_DESCRIPTOR_BYTES, plan, sizeof(*plan)) ||
        overlaps_output(encode_parameters, PHOTO_SCOPE_239_JPEG_PARAMETER_BYTES, plan, sizeof(*plan)) ||
        overlaps_output(alignment, sizeof(*alignment), plan, sizeof(*plan))) return 0;

    uint32_t canvas_width = read_u16(yc_descriptor);
    uint32_t canvas_height = read_u16(yc_descriptor + 2u);
    uint32_t valid_width = read_u16(yc_descriptor + 4u);
    uint32_t valid_height = read_u16(yc_descriptor + 6u);
    uint32_t valid_x = read_u16(yc_descriptor + 8u);
    uint32_t valid_y = read_u16(yc_descriptor + 10u);
    PhotoScope239Rect crop;
    if (valid_x + valid_width > canvas_width || valid_y + valid_height > canvas_height ||
        read_u16(encode_parameters + 0x18u) != valid_width ||
        read_u16(encode_parameters + 0x1au) != valid_height ||
        read_u16(encode_parameters + 0x1cu) != valid_width ||
        read_u16(encode_parameters + 0x1eu) != valid_height ||
        !photo_scope_239_crop(valid_width, valid_height, alignment, &crop)) return 0;

    uint32_t offset_x = valid_x + crop.x;
    uint32_t offset_y = valid_y + crop.y;
    if ((offset_x & (alignment->x - 1u)) != 0u ||
        (offset_y & (alignment->y - 1u)) != 0u) return 0;

    for (uint32_t index = 0u; index < PHOTO_SCOPE_239_YC_DESCRIPTOR_BYTES; ++index) {
        plan->yc_descriptor[index] = yc_descriptor[index];
    }
    for (uint32_t index = 0u; index < PHOTO_SCOPE_239_JPEG_PARAMETER_BYTES; ++index) {
        plan->encode_parameters[index] = encode_parameters[index];
    }
    write_u16(plan->yc_descriptor + 4u, crop.width);
    write_u16(plan->yc_descriptor + 6u, crop.height);
    write_u16(plan->yc_descriptor + 8u, offset_x);
    write_u16(plan->yc_descriptor + 10u, offset_y);
    write_u16(plan->encode_parameters + 0x18u, crop.width);
    write_u16(plan->encode_parameters + 0x1au, crop.height);
    write_u16(plan->encode_parameters + 0x1cu, crop.width);
    write_u16(plan->encode_parameters + 0x1eu, crop.height);
    plan->crop = crop;
    return 1;
}

int photo_scope_239_prepare_yc_geometry(
    const uint8_t geometry[PHOTO_SCOPE_239_YC_GEOMETRY_BYTES],
    const PhotoScope239Alignment *alignment, PhotoScope239YcPlan *plan) {
    if (!geometry || !alignment || !plan ||
        overlaps_output(geometry, PHOTO_SCOPE_239_YC_GEOMETRY_BYTES, plan, sizeof(*plan)) ||
        overlaps_output(alignment, sizeof(*alignment), plan, sizeof(*plan))) return 0;

    uint32_t width = read_u16(geometry + 12u);
    uint32_t height = read_u16(geometry + 14u);
    uint32_t offset_x = read_u16(geometry + 8u);
    uint32_t offset_y = read_u16(geometry + 10u);
    PhotoScope239Rect crop;
    if (read_u16(geometry) != width || read_u16(geometry + 2u) != height ||
        read_u16(geometry + 20u) != width || read_u16(geometry + 22u) != height ||
        read_u16(geometry + 16u) != 0u || read_u16(geometry + 18u) != 0u ||
        offset_x + width > read_u16(geometry + 4u) ||
        offset_y + height > read_u16(geometry + 6u) ||
        !photo_scope_239_crop(width, height, alignment, &crop)) return 0;
    offset_x += crop.x;
    offset_y += crop.y;
    if ((offset_x & (alignment->x - 1u)) != 0u ||
        (offset_y & (alignment->y - 1u)) != 0u) return 0;

    for (uint32_t index = 0u; index < PHOTO_SCOPE_239_YC_GEOMETRY_BYTES; ++index) {
        plan->geometry[index] = geometry[index];
    }
    write_u16(plan->geometry, crop.width);
    write_u16(plan->geometry + 2u, crop.height);
    write_u16(plan->geometry + 8u, offset_x);
    write_u16(plan->geometry + 10u, offset_y);
    write_u16(plan->geometry + 12u, crop.width);
    write_u16(plan->geometry + 14u, crop.height);
    write_u16(plan->geometry + 20u, crop.width);
    write_u16(plan->geometry + 22u, crop.height);
    plan->crop = crop;
    return 1;
}
