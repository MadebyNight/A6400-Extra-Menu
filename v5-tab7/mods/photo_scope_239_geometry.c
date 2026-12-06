#include "photo_scope_239_geometry.h"

static int valid_alignment(uint32_t alignment) {
    return alignment != 0u && alignment <= PHOTO_SCOPE_239_MAX_DIMENSION &&
           (alignment & (alignment - 1u)) == 0u;
}

static uint32_t ratio_error(uint32_t width, uint32_t height) {
    uint32_t horizontal = width * PHOTO_SCOPE_239_DENOMINATOR;
    uint32_t vertical = height * PHOTO_SCOPE_239_NUMERATOR;
    return horizontal >= vertical ? horizontal - vertical : vertical - horizontal;
}

static uint32_t centered_offset(uint32_t available, uint32_t alignment) {
    uint32_t lower = (available / 2u) & ~(alignment - 1u);
    uint32_t upper = lower + alignment;
    if (upper <= available && upper * 2u - available < available - lower * 2u) {
        return upper;
    }
    return lower;
}

int photo_scope_239_crop(uint32_t source_width, uint32_t source_height,
                         const PhotoScope239Alignment *alignment,
                         PhotoScope239Rect *crop) {
    if (!crop) return 0;
    crop->x = 0u;
    crop->y = 0u;
    crop->width = 0u;
    crop->height = 0u;
    if (!alignment || source_width == 0u || source_height == 0u ||
        source_width > PHOTO_SCOPE_239_MAX_DIMENSION ||
        source_height > PHOTO_SCOPE_239_MAX_DIMENSION ||
        !valid_alignment(alignment->width) || !valid_alignment(alignment->height) ||
        !valid_alignment(alignment->x) || !valid_alignment(alignment->y)) return 0;

    uint32_t fitted_width = source_width;
    if (source_width * PHOTO_SCOPE_239_DENOMINATOR >
        source_height * PHOTO_SCOPE_239_NUMERATOR) {
        fitted_width = source_height * PHOTO_SCOPE_239_NUMERATOR /
                       PHOTO_SCOPE_239_DENOMINATOR;
    }
    uint32_t width = fitted_width & ~(alignment->width - 1u);
    if (width == 0u) return 0;

    uint32_t ideal_height = width * PHOTO_SCOPE_239_DENOMINATOR /
                            PHOTO_SCOPE_239_NUMERATOR;
    uint32_t lower_height = ideal_height & ~(alignment->height - 1u);
    uint32_t upper_height = lower_height + alignment->height;
    uint32_t height = lower_height;
    if (upper_height <= source_height &&
        (lower_height == 0u ||
         (uint64_t)ratio_error(width, upper_height) * lower_height <=
         (uint64_t)ratio_error(width, lower_height) * upper_height)) {
        height = upper_height;
    }
    if (height == 0u || height > source_height) return 0;

    crop->x = centered_offset(source_width - width, alignment->x);
    crop->y = centered_offset(source_height - height, alignment->y);
    crop->width = width;
    crop->height = height;
    return 1;
}
