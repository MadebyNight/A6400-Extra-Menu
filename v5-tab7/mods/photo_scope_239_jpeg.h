#ifndef PHOTO_SCOPE_239_JPEG_H
#define PHOTO_SCOPE_239_JPEG_H

#include "photo_scope_239_geometry.h"

#define PHOTO_SCOPE_239_YC_DESCRIPTOR_BYTES 12u
#define PHOTO_SCOPE_239_JPEG_PARAMETER_BYTES 36u

typedef struct {
    uint8_t yc_descriptor[PHOTO_SCOPE_239_YC_DESCRIPTOR_BYTES];
    uint8_t encode_parameters[PHOTO_SCOPE_239_JPEG_PARAMETER_BYTES];
    PhotoScope239Rect crop;
} PhotoScope239JpegPlan;

int photo_scope_239_prepare_jpeg(
    const uint8_t yc_descriptor[PHOTO_SCOPE_239_YC_DESCRIPTOR_BYTES],
    const uint8_t encode_parameters[PHOTO_SCOPE_239_JPEG_PARAMETER_BYTES],
    const PhotoScope239Alignment *alignment, PhotoScope239JpegPlan *plan);

#endif
