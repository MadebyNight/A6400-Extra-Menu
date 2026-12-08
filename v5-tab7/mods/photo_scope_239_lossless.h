#ifndef PHOTO_SCOPE_239_LOSSLESS_H
#define PHOTO_SCOPE_239_LOSSLESS_H

#include "photo_scope_239_geometry.h"

typedef struct {
    uint32_t bytes;
    uint32_t source_width;
    uint32_t source_height;
    PhotoScope239Rect crop;
} PhotoScope239LosslessResult;

/* Baseline sequential JPEG, one interleaved scan. Buffers must be disjoint.
 * header_bytes preserves the Sony screennail's reserved prefix (0 or 0xa4).
 * Failure leaves the source and result intact. The scratch output is disposable.
 */
int photo_scope_239_lossless(const uint8_t *source, uint32_t source_bytes,
                             uint32_t header_bytes, uint8_t *output,
                             uint32_t capacity, uint32_t height_alignment,
                             PhotoScope239LosslessResult *result);

#endif
