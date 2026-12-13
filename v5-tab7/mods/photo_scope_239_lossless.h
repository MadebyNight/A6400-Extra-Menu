#ifndef PHOTO_SCOPE_239_LOSSLESS_H
#define PHOTO_SCOPE_239_LOSSLESS_H

#include "photo_scope_239_geometry.h"

typedef struct {
    uint32_t bytes;
    uint32_t source_width;
    uint32_t source_height;
    PhotoScope239Rect crop;
} PhotoScope239LosslessResult;

/* A small, read-only prepared transaction for a baseline scan without restart
 * markers. The input must remain unchanged between prepare and commit.
 * Opaque storage contains at most four entropy spans and three DC patches.
 */
typedef struct {
    PhotoScope239LosslessResult result;
    uint32_t source_bytes, scan_offset, sof_offset, operations;
    uint32_t operation[4][8];
} PhotoScope239LosslessPlan;

#define PHOTO_SCOPE_239_WORKSPACE_BYTES 0x7000u

int photo_scope_239_prepare_with_workspace(const uint8_t *source, uint32_t source_bytes,
                                           uint32_t header_bytes, uint32_t height_alignment,
                                           PhotoScope239LosslessPlan *plan, void *workspace);

int photo_scope_239_lossless_prepare(const uint8_t *source, uint32_t source_bytes,
                                     uint32_t header_bytes, uint32_t height_alignment,
                                     PhotoScope239LosslessPlan *plan);

/* No allocation, parsing or syscall can fail after a valid preparation. The
 * prepared output always trails unread input, including byte stuffing.
 */
void photo_scope_239_lossless_commit(uint8_t *source, const PhotoScope239LosslessPlan *plan);

/* Baseline sequential JPEG, one interleaved scan. Buffers must be disjoint.
 * header_bytes preserves the Sony screennail's reserved prefix (0 or 0xa4).
 * Failure leaves the source and result intact. The scratch output is disposable.
 */
int photo_scope_239_lossless(const uint8_t *source, uint32_t source_bytes,
                             uint32_t header_bytes, uint8_t *output,
                             uint32_t capacity, uint32_t height_alignment,
                             PhotoScope239LosslessResult *result);

#endif
