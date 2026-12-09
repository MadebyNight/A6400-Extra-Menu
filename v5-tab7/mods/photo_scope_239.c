/* Photo-only 2.39:1 JPEG MCU-row crop at the stock JPEG header/writer boundary.
 * ILCE-6400 FW 2.00 / 2019 libraries. RAW buffers are read only.
 */
#include "photo_scope_239_lossless.h"

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
extern void photo_scope_239_original_header(void);
extern void photo_scope_239_guides_enable(int enabled);

typedef struct {
    uint32_t source, old_bytes, bytes, prefix;
    PhotoScope239Rect crop;
} CroppedSegment;

typedef struct {
    uint32_t source_exif;
    CroppedSegment segments[3];
} CroppedImage;

typedef struct {
    volatile uint32_t enabled;
    uint32_t busy, completed, errors, next_image;
    CroppedImage images[8];
} PhotoScopeState;

typedef struct {
    uint8_t *scratch;
    uint32_t map_bytes;
    CroppedSegment segment;
} PreparedSegment;

_Static_assert(sizeof(PhotoScopeState) <= 1024u, "PhotoScope239 state exceeds SMOD bss");
#define ST ((PhotoScopeState *)__smod_bss)

static long syscall3(long number, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = number;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static long syscall6(long number, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = number;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}

static void *allocate(uint32_t address, uint32_t size) {
    long value = syscall6(192, address, size, 3, address ? 0x8032 : 0x8022, -1, 0);
    return (uint32_t)value >= 0xfffff000u ? (void *)0 : (void *)value;
}

static void copy_bytes(uint8_t *output, const uint8_t *input, uint32_t count) {
    for (uint32_t index = 0; index < count; ++index) output[index] = input[index];
}

static void log_event(const char *text, uint32_t size) {
    syscall3(39, (long)"/tmp_bt/mods", 0755, 0);
    long fd = syscall3(5, (long)"/tmp_bt/mods/photo_scope_239.log", 0x441, 0644);
    if (fd >= 0) {
        syscall3(4, fd, (long)text, size);
        syscall3(6, fd, 0, 0);
    }
}

static void log_number(uint32_t value) {
    char text[9];
    for (uint32_t index = 0; index < 8u; ++index) {
        uint32_t digit = (value >> (28u - index * 4u)) & 15u;
        text[index] = (char)(digit < 10u ? '0' + digit : 'a' + digit - 10u);
    }
    text[8] = '\n';
    log_event(text, sizeof(text));
}

static int overlaps(uint32_t a, uint32_t size, uint32_t b, uint32_t other_size) {
    return a <= b ? b - a < size : a - b < other_size;
}

static uint32_t read_hex(const char **text) {
    uint32_t value = 0;
    for (;;) {
        uint32_t digit = (uint8_t)**text;
        if (digit >= '0' && digit <= '9') digit -= '0';
        else if (digit >= 'a' && digit <= 'f') digit -= 'a' - 10u;
        else break;
        value = value * 16u + digit;
        ++*text;
    }
    return value;
}

/* MAP_FIXED must stay within the existing writable JPEG VMA, including the
 * stock writer's padding. Never replace a neighbouring mapping on size drift.
 */
static int mapping_contains(uint32_t address, uint32_t size, int writable) {
    if (address < 0x10000u || !size || size > 0xffffffffu - address) return 0;
    long fd = syscall3(5, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return 0;
    char buffer[1024], prefix[40];
    uint32_t used = 0;
    int found = 0;
    long count;
    while (!found && (count = syscall3(3, fd, (long)buffer, sizeof(buffer))) > 0) {
        for (long index = 0; index < count; ++index) {
            char character = buffer[index];
            if (character != '\n') {
                if (used + 1u < sizeof(prefix)) prefix[used++] = character;
                continue;
            }
            prefix[used] = 0;
            const char *cursor = prefix;
            uint32_t start = read_hex(&cursor);
            if (*cursor == '-') {
                ++cursor;
                uint32_t end = read_hex(&cursor);
                if (end > start && prefix + used - cursor >= 4 &&
                    *cursor == ' ' && cursor[1] == 'r' && (!writable || cursor[2] == 'w') &&
                    cursor[3] == '-' && address >= start && address < end && size <= end - address) {
                    found = 1;
                    break;
                }
            }
            used = 0;
        }
    }
    syscall3(6, fd, 0, 0);
    return found;
}

static int supported_library(const char *path, uint32_t size, uint32_t expected_hash) {
    long fd = syscall3(5, (long)path, 0, 0);
    if (fd < 0) return 0;
    int ok = syscall3(19, fd, 0, 2) == (long)size && syscall3(19, fd, 0, 0) == 0;
    uint8_t buffer[1024];
    uint32_t hash = 0x811c9dc5u;
    for (uint32_t count = 0; ok && count < 64u; ++count) {
        ok = syscall3(3, fd, (long)buffer, sizeof(buffer)) == sizeof(buffer);
        for (uint32_t index = 0; ok && index < sizeof(buffer); ++index) {
            hash = (hash ^ buffer[index]) * 0x01000193u;
        }
    }
    syscall3(6, fd, 0, 0);
    return ok && hash == expected_hash;
}

/* MAP_PRIVATE at the writer's existing JPEG virtual address breaks DMM physical
 * aliases while retaining the stock writer's address/ownership bookkeeping.
 * The stock unmap closes this private VMA through its existing lifetime.
 */
static int prepare_segment(uint32_t *info, uint32_t offset, uint32_t prefix,
                            PreparedSegment *prepared, uint32_t *raw) {
    uint32_t address = info[offset / 4u], size = info[offset / 4u + 1u];
    uint32_t map_bytes = offset == 0xA0u ? (size + 4095u) & ~4095u :
                                         (size + 0x8000u) & ~0x7fffu;
    if (!address || address >= 0x60000000u || size < prefix + 16u || size > 0x2000000u ||
        (address & 4095u) || address + map_bytes > 0x60000000u) return 0;
    if (overlaps(address, map_bytes, (uint32_t)info, 0xCC8u) ||
        overlaps(address, map_bytes, info[0], 0x6Cu)) return 0;
    if (raw) {
        if (overlaps(address, map_bytes, raw[0], 0x6Cu)) return 0;
        for (uint32_t index = 0; index < 0xC0u / 4u; index += 4u) {
            if (raw[index] && raw[index + 1u] &&
                overlaps(address, map_bytes, raw[index], raw[index + 1u])) return 0;
        }
    }
    for (uint32_t index = 0; index < 0xC0u / 4u; index += 4u) {
        if (index != offset / 4u && info[index] && info[index + 1u] &&
            overlaps(address, map_bytes, info[index], info[index + 1u])) return 0;
    }
    if (!mapping_contains(address, map_bytes, 1)) return 0;
    uint8_t *scratch = allocate(0, map_bytes * 2u);
    if (!scratch) return 0;
    PhotoScope239LosslessResult result;
    copy_bytes(scratch, (const uint8_t *)address, map_bytes);
    int ok = photo_scope_239_lossless(scratch, size, prefix, scratch + map_bytes,
                                      map_bytes, offset == 0x90u ? 8u : 1u, &result);
    if (ok && offset != 0xA0u) {
        const uint32_t *exif = (const uint32_t *)info[0];
        uint32_t dimension = offset == 0x90u ? 0x5Cu / 4u : 0x64u / 4u;
        ok = result.source_width == exif[dimension] && result.source_height == exif[dimension + 1u];
    }
    if (ok && result.bytes <= size) {
        prepared->scratch = scratch;
        prepared->map_bytes = map_bytes;
        prepared->segment = (CroppedSegment){address, size, result.bytes, prefix, result.crop};
        return 1;
    }
    syscall3(91, (long)scratch, map_bytes * 2u, 0);
    return 0;
}

static void release_prepared(PreparedSegment *prepared) {
    if (prepared->scratch) syscall3(91, (long)prepared->scratch, prepared->map_bytes * 2u, 0);
}

static void apply_info(uint32_t *info, const CroppedImage *image) {
    info[0x94 / 4] = image->segments[0].bytes;
    info[0xA4 / 4] = image->segments[1].bytes;
    info[0xB4 / 4] = image->segments[2].bytes;
}

/* Called by the register-preserving trampoline before the stock header builder. */
void photo_scope_239_before_header(uint32_t *info) {
    PhotoScopeState *state = ST;
    if (!state->enabled && !state->completed) return;
    if (((uint32_t)info & 3u) || !mapping_contains((uint32_t)info, 0xCC8u, 1) ||
        (info[0] & 3u) || !mapping_contains(info[0], 0x6Cu, 1)) return;
    while (__sync_lock_test_and_set(&state->busy, 1u)) {
        uint32_t delay[2] = {0, 1000000u};
        syscall3(162, (long)delay, 0, 0);
    }
    const uint8_t *main_payload = (const uint8_t *)info[0x90u / 4u];
    uint32_t main_bytes = info[0x94u / 4u];
    /* The helper also builds ARW headers with a different segment layout. */
    if ((uint32_t)main_payload < 0x10000u || (uint32_t)main_payload >= 0x60000000u ||
        main_bytes < 16u || main_bytes > 0x2000000u ||
        !mapping_contains((uint32_t)main_payload, 2u, 0) || main_payload[0] != 255u ||
        (main_payload[1] != 0xDBu && main_payload[1] != 0xD8u &&
         (main_payload[1] < 0xE0u || main_payload[1] > 0xEFu))) {
        __sync_lock_release(&state->busy);
        return;
    }
    uint32_t *exif = (uint32_t *)info[0];
    for (uint32_t index = 0; index < 8u; ++index) {
        const CroppedImage *image = &state->images[index];
        if (image->source_exif == info[0] && image->segments[0].source == info[0x90 / 4] &&
            image->segments[1].source == info[0xA0 / 4] &&
            image->segments[2].source == info[0xB0 / 4] &&
            exif[0x5C / 4] == image->segments[0].crop.width &&
            exif[0x68 / 4] == image->segments[2].crop.height &&
            exif[0x60 / 4] == image->segments[0].crop.height) {
            apply_info(info, image);
            __sync_lock_release(&state->busy);
            return;
        }
    }
    if (!state->enabled) {
        __sync_lock_release(&state->busy);
        return;
    }
    if (exif[0x5C / 4] < 160u || exif[0x5C / 4] > 8192u || exif[0x60 / 4] > 8192u ||
        !info[0xA0 / 4] || info[0xA4 / 4] > 0x10000u) {
        __sync_lock_release(&state->busy);
        return;
    }
    uint32_t *raw = info + (0xC10u - 8u) / 4u;
    if (!raw[0]) raw = 0;
    if (raw && raw[0] == info[0]) goto fail;
    PreparedSegment prepared[3];
    for (uint32_t index = 0; index < 3u; ++index) prepared[index].scratch = 0;
    uint32_t prepared_count = 0;
    for (uint32_t index = 0; index < 3u; ++index) {
        if (!prepare_segment(info, 0x90u + index * 0x10u, index == 2u ? 0xA4u : 0u,
                              &prepared[index], raw)) {
            log_event("prepare-failed\n", 15);
            log_number(index);
            log_number(info[0x90u / 4u + index * 4u]);
            log_number(info[0x94u / 4u + index * 4u]);
            if (raw) {
                for (uint32_t word = 0; word < 0xC0u / 4u; word += 4u) {
                    log_number(raw[word]);
                    log_number(raw[word + 1u]);
                }
            }
            break;
        }
        ++prepared_count;
    }
    uint32_t mapped_count = 0;
    if (prepared_count == 3u) {
        for (uint32_t index = 0; index < 3u; ++index) {
            if (allocate(prepared[index].segment.source, prepared[index].map_bytes) !=
                (void *)prepared[index].segment.source) break;
            ++mapped_count;
        }
    }
    if (mapped_count != 3u) {
        for (uint32_t index = 0; index < mapped_count; ++index) {
            copy_bytes((uint8_t *)prepared[index].segment.source, prepared[index].scratch,
                       prepared[index].map_bytes);
        }
        for (uint32_t index = 0; index < 3u; ++index) release_prepared(&prepared[index]);
        goto fail;
    }
    CroppedImage *image = &state->images[state->next_image++ & 7u];
    image->source_exif = info[0];
    for (uint32_t index = 0; index < 3u; ++index) {
        PreparedSegment *segment = &prepared[index];
        copy_bytes((uint8_t *)segment->segment.source, segment->scratch + segment->map_bytes,
                   segment->segment.bytes);
        image->segments[index] = segment->segment;
        release_prepared(segment);
    }
    apply_info(info, image);
    exif[0x60 / 4] = image->segments[0].crop.height;
    exif[0x68 / 4] = image->segments[2].crop.height;
    ++state->completed;
    log_event("jpeg-cropped\n", 13);
    __sync_lock_release(&state->busy);
    return;
fail:
    ++state->errors;
    log_event("crop-failed\n", 12);
    __sync_lock_release(&state->busy);
}

int photo_scope_239_on(int reason) {
    (void)reason;
    ST->enabled = supported_library("/usr/lib/libmpr.so", 12740352u, 0x68465095u) &&
                  supported_library("/usr/lib/libObj.so", 20860436u, 0xeb44c6e7u) &&
                  supported_library("/usr/lib/viewUnified2.so", 11530552u, 0xe6bfb74fu);
    if (!ST->enabled) {
        log_event("unsupported-library\n", 20);
        return -1;
    }
    log_event("enabled\n", 8);
    photo_scope_239_guides_enable(1);
    return 0;
}

int photo_scope_239_off(int reason) {
    (void)reason;
    ST->enabled = 0;
    photo_scope_239_guides_enable(0);
    log_event("disabled\n", 9);
    return 0;
}
