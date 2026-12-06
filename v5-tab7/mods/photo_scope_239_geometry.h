#ifndef PHOTO_SCOPE_239_GEOMETRY_H
#define PHOTO_SCOPE_239_GEOMETRY_H

#include <stdint.h>

#define PHOTO_SCOPE_239_NUMERATOR 239u
#define PHOTO_SCOPE_239_DENOMINATOR 100u
#define PHOTO_SCOPE_239_MAX_DIMENSION 65535u

typedef struct {
    uint32_t width;
    uint32_t height;
    uint32_t x;
    uint32_t y;
} PhotoScope239Alignment;

typedef struct {
    uint32_t x;
    uint32_t y;
    uint32_t width;
    uint32_t height;
} PhotoScope239Rect;

int photo_scope_239_crop(uint32_t source_width, uint32_t source_height,
                         const PhotoScope239Alignment *alignment,
                         PhotoScope239Rect *crop);

#endif
