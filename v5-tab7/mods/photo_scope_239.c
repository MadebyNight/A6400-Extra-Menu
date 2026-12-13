/* Photo-only 2.39:1 JPEG MCU-row crop at the stock JPEG header/writer boundary.
 * ILCE-6400 FW 2.00 / 2019 libraries. RAW buffers are read only.
 */
#include "photo_scope_239_lossless.h"

extern uint8_t __smod_bss[] __attribute__((visibility("hidden"), aligned(4)));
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
    uint32_t busy, completed, errors, next_image, memory_samples;
    uint8_t *idle_workspace;
    CroppedImage images[8];
#ifdef PHOTO_TRACE_ONCE
    uint32_t attempted, free_kib;
#endif
} PhotoScopeState;

typedef struct {
    uint8_t *scratch;
    uint32_t map_bytes;
    CroppedSegment segment;
    PhotoScope239LosslessPlan plan;
} PreparedSegment;

_Static_assert(sizeof(PhotoScopeState) <= 1024u, "PhotoScope239 state exceeds SMOD bss");
#define ST ((PhotoScopeState *)__smod_bss)
#define PAGE_BITMAP_BYTES 0x20000u
#define NORMAL_LOW_KIB (256u * 4u)
#define NORMAL_HIGH_KIB (320u * 4u)
#define CAPTURE_RESERVE_KIB (NORMAL_HIGH_KIB + 512u)
#define NORMAL_MIN_KIB (32u * 4u)
#define SMALL_COPY_LIMIT (4u * 4096u)
_Static_assert(PHOTO_SCOPE_239_WORKSPACE_BYTES <= PAGE_BITMAP_BYTES, "Workspace exceeds PFN bitmap");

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

static uint32_t capture_free_kib(void) {
    long fd = syscall3(5, (long)"/proc/meminfo", 0, 0);
    if (fd < 0) return 0;
    char text[128];
    uint32_t used = 0;
    for (uint32_t attempt = 0; attempt < 16u && used < sizeof(text); ++attempt) {
        long count = syscall3(3, fd, (long)(text + used), sizeof(text) - used);
        if (count == -4) continue;
        if (count <= 0 || (uint32_t)count > sizeof(text) - used) break;
        used += (uint32_t)count;
    }
    syscall3(6, fd, 0, 0);
    for (uint32_t start = 0; start + 12u <= used; ++start) {
        if (start && text[start - 1u] != '\n') continue;
        uint32_t index = 0;
        while (index < 8u && text[start + index] == "MemFree:"[index]) ++index;
        if (index != 8u) continue;
        index += start;
        while (index < used && (text[index] == ' ' || text[index] == '\t')) ++index;
        uint32_t free_kib = 0;
        while (index < used && text[index] >= '0' && text[index] <= '9') {
            if (free_kib > 1000000u) return 0;
            free_kib = free_kib * 10u + (uint32_t)(text[index++] - '0');
        }
        while (index < used && (text[index] == ' ' || text[index] == '\t')) ++index;
        if (index + 3u > used || text[index] != 'k' || text[index + 1u] != 'B' ||
            text[index + 2u] != '\n' || free_kib > 112544u) return 0;
        return free_kib;
    }
    return 0;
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

static int has_capture_memory(uint32_t extra_bytes, uint32_t reserve_kib) {
    uint32_t free_kib = capture_free_kib();
#ifdef PHOTO_TRACE_ONCE
    ST->free_kib = free_kib;
#endif
    if (ST->memory_samples < 12u) {
        ++ST->memory_samples;
        log_event("free-kib\n", 9);
        log_number(free_kib);
    }
    if (free_kib >= reserve_kib + (extra_bytes + 1023u) / 1024u) return 1;
    log_event("memory-low\n", 11);
    return 0;
}

static uint8_t *new_workspace(uint32_t reserve_kib) {
    if (!has_capture_memory(PAGE_BITMAP_BYTES, reserve_kib)) return 0;
    uint8_t *workspace = allocate(0, PAGE_BITMAP_BYTES);
    if (workspace) {
        for (uint32_t byte = 0; byte < PAGE_BITMAP_BYTES; byte += 4096u)
            ((volatile uint8_t *)workspace)[byte] = 0;
    }
    return workspace;
}

static uint8_t *take_workspace(void) {
    return __sync_lock_test_and_set(&ST->idle_workspace, (uint8_t *)0);
}

static void free_workspace(uint8_t *workspace) {
    if (workspace) syscall3(91, (long)workspace, PAGE_BITMAP_BYTES, 0);
}

static void return_workspace(uint8_t *workspace) {
    if (!__sync_bool_compare_and_swap(&ST->idle_workspace, (uint8_t *)0, workspace))
        free_workspace(workspace);
    if (!ST->enabled) free_workspace(take_workspace());
}

static uint32_t monotonic_ms(void) {
    uint32_t time[2] = {0, 0};
    if (syscall3(263, 1, (long)time, 0)) return 0;
    return time[0] * 1000u + time[1] / 1000000u;
}

#ifdef PHOTO_TRACE_ONCE
#include "photo_scope_239_trace.h"
#endif

/* One bounded log write after the transaction: segment preparation and page
 * moves can be distinguished from the stock writer's later card I/O.
 */
static void log_crop_timing(uint32_t started, const uint32_t phases[4]) {
    if (!started) return;
    char text[44] = "crop-ms\n";
    for (uint32_t index = 0; index < 4u; ++index) {
        uint32_t elapsed = phases[index] ? phases[index] - started : 0xffffffffu;
        for (uint32_t digit = 0; digit < 8u; ++digit) {
            uint32_t value = (elapsed >> (28u - digit * 4u)) & 15u;
            text[8u + index * 9u + digit] = (char)(value < 10u ? '0' + value : 'a' + value - 10u);
        }
        text[16u + index * 9u] = '\n';
    }
    log_event(text, sizeof(text));
}

void photo_scope_239_grid_diagnostic(uint32_t widget, uint32_t appearance) {
    log_event("photo-grid\n", 11);
    log_number(widget);
    log_number(appearance);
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

static int write_all(long fd, const void *data, uint32_t bytes) {
    const uint8_t *cursor = data;
    /* Bounded even on repeated EINTR or a broken filesystem. A missing footer
     * makes an incomplete diagnostic unambiguously invalid to the decoder.
     */
    for (uint32_t attempt = 0; bytes && attempt < 128u; ++attempt) {
        long count = syscall3(4, fd, (long)cursor, bytes);
        if (count == -4) continue;
        if (count <= 0 || (uint32_t)count > bytes) return 0;
        cursor += count;
        bytes -= (uint32_t)count;
    }
    return bytes == 0;
}

static uint32_t save_proc(long fd, const char *path, uint32_t limit, uint32_t *bytes) {
    long input = syscall3(5, (long)path, 0, 0);
    if (input < 0) return 2u;
    char buffer[1024];
    uint32_t status = 4u;
    for (uint32_t block = 0; block < limit; ++block) {
        long count = syscall3(3, input, (long)buffer, sizeof(buffer));
        if (count <= 0) { status = count ? 2u : 1u; break; }
        if (!write_all(fd, buffer, (uint32_t)count)) { status = 8u; break; }
        *bytes += (uint32_t)count;
    }
    syscall3(6, input, 0, 0);
    return status;
}

/* PSF2: seven LE u32 words, JpgInfo[0xc0], Exif[0x6c], optional RAW[0xc0],
 * failure-time maps + meminfo, then END2/maps_bytes/meminfo_bytes/status.
 * Only descriptors and proc text are saved, never image payload.
 */
static void save_failure_context(uint32_t *info, const uint32_t *raw,
                                  uint32_t segment, uint32_t stage) {
    long fd = syscall3(5, (long)"/tmp_bt/mods/photo_scope_239.failure", 0x241, 0600);
    if (fd < 0) return;
    uint32_t header[7] = {0x32465350u, (uint32_t)info, info[0],
                          (uint32_t)raw, segment, stage, raw ? 0xC0u : 0u};
    if (write_all(fd, header, sizeof(header)) && write_all(fd, info, 0xC0u) &&
        write_all(fd, (void *)info[0], 0x6Cu) && (!raw || write_all(fd, raw, 0xC0u))) {
        uint32_t footer[4] = {0x32444E45u, 0, 0, 0};
        footer[3] = save_proc(fd, "/proc/self/maps", 64u, &footer[1]);
        if (footer[3] != 8u) {
            footer[3] |= save_proc(fd, "/proc/meminfo", 8u, &footer[2]) << 8;
            if (!(footer[3] & 0x800u)) write_all(fd, footer, sizeof(footer));
        }
    }
    syscall3(6, fd, 0, 0);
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

static int segment_mapping_error(uint32_t *info, uint32_t offset,
                                  uint32_t map_bytes, uint32_t *raw) {
    uint32_t address = info[offset / 4u];
    if (address + map_bytes > 0x60000000u) return -1;
    if (overlaps(address, map_bytes, (uint32_t)info, 0xCC8u) ||
        overlaps(address, map_bytes, info[0], 0x6Cu)) return -2;
    if (raw) {
        if (overlaps(address, map_bytes, raw[0], 0x6Cu)) return -3;
        for (uint32_t index = 0; index < 0xC0u / 4u; index += 4u) {
            if (raw[index] && raw[index + 1u] &&
                overlaps(address, map_bytes, raw[index], raw[index + 1u])) return -3;
        }
    }
    for (uint32_t index = 0; index < 0xC0u / 4u; index += 4u) {
        if (index != offset / 4u && info[index] && info[index + 1u] &&
            overlaps(address, map_bytes, info[index], info[index + 1u])) return -4;
    }
    return mapping_contains(address, map_bytes, 1) ? 0 : -5;
}

/* A sparse PFN bitmap covers the verified sub-4GiB BIONZ physical address
 * space. It is a small, demand-zero 128KiB reservation, not an image copy.
 * Pagemap is read in blocks; missing/non-present/unknown pages refuse in-place
 * writes. Device PFN mappings are checked just like normal RAM pages.
 */
static int visit_pages(long fd, uint32_t address, uint32_t bytes,
                        uint8_t *bitmap, int insert, int sparse) {
    if (!address || address >= 0x60000000u || !bytes || bytes > 0x60000000u - address) return -1;
    uint32_t first = address >> 12u, last = (address + bytes - 1u) >> 12u;
    if (syscall3(19, fd, (long)(first * 8u), 0) != (long)(first * 8u)) return -1;
    uint32_t *entries = (uint32_t *)(__smod_bss + 4096u);
    int aliases = 0;
    for (uint32_t page = first; page <= last;) {
        uint32_t count = last - page + 1u;
        if (count > 512u) count = 512u;
        uint32_t wanted = count * 8u, received = 0;
        for (uint32_t attempt = 0; received < wanted && attempt < 1024u; ++attempt) {
            long read = syscall3(3, fd, (long)((uint8_t *)entries + received), wanted - received);
            if (read == -4) continue;
            if (read <= 0 || (uint32_t)read > wanted - received) return -1;
            received += (uint32_t)read;
        }
        if (received != wanted) return -1;
        for (uint32_t index = 0; index < count; ++index) {
            uint32_t low = entries[index * 2u], high = entries[index * 2u + 1u];
            if (!(high & 0x80000000u)) {
                if (sparse) continue;
                return -1;
            }
            if (high & 0x407fffffu || !low || low >= 0x100000u) return -1;
            uint8_t mask = (uint8_t)(1u << (low & 7u));
            if (bitmap[low >> 3u] & mask) aliases = 1;
            if (insert) bitmap[low >> 3u] |= mask;
        }
        page += count;
    }
    return aliases;
}

static int protect_other_mappings(long pages, uint8_t *bitmap, PreparedSegment prepared[3]) {
    long fd = syscall3(5, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return 0;
    char buffer[1024], prefix[40];
    uint32_t used = 0, lines = 0, covered = 0;
    int ok = 1;
    long count;
    while (ok && (count = syscall3(3, fd, (long)buffer, sizeof(buffer))) > 0) {
        for (long index = 0; ok && index < count; ++index) {
            char character = buffer[index];
            if (character != '\n') {
                if (used + 1u < sizeof(prefix)) prefix[used++] = character;
                continue;
            }
            if (++lines > 4096u) { ok = 0; break; }
            prefix[used] = 0;
            const char *cursor = prefix;
            uint32_t start = read_hex(&cursor);
            if (*cursor++ != '-') { ok = 0; break; }
            uint32_t end = read_hex(&cursor);
            if (end <= start || ((start | end) & 4095u) || prefix + used - cursor < 4 ||
                *cursor != ' ' || (start >= 0x60000000u && (start != 0xffff0000u || end != 0xffff1000u))) {
                ok = 0;
                break;
            }
            /* Unmapped guards and the high vectors page cannot own JPEG data.
             * Every other resident process page is protected, including RAW
             * samples not described by the small header JpgInfo structure.
             */
            if (start < 0x60000000u &&
                (cursor[1] == 'r' || cursor[2] == 'w' || cursor[3] == 'x')) {
                if (end > 0x60000000u) { ok = 0; break; }
                uint32_t current = start;
                while (ok && current < end) {
                    uint32_t next = end;
                    int jpeg = 0;
                    for (uint32_t segment = 0; segment < 3u; ++segment) {
                        uint32_t address = prepared[segment].segment.source;
                        uint32_t limit = address + prepared[segment].map_bytes;
                        if (current >= address && current < limit) {
                            if (current != address || limit > end || cursor[1] != 'r' ||
                                cursor[2] != 'w' || cursor[3] != '-') { ok = 0; break; }
                            covered |= 1u << segment;
                            next = limit;
                            jpeg = 1;
                            break;
                        }
                        if (address > current && address < next) next = address;
                    }
                    if (ok && !jpeg) ok = visit_pages(pages, current, next - current, bitmap, 1, 1) >= 0;
                    current = next;
                }
            }
            used = 0;
        }
    }
    if (count < 0 || used || covered != 7u) ok = 0;
    syscall3(6, fd, 0, 0);
    return ok;
}

static int protect_physical_aliases(uint32_t *info, uint32_t *raw,
                                     PreparedSegment prepared[3], uint8_t *bitmap, uint32_t *reserve_kib) {
    long fd = syscall3(5, (long)"/proc/self/pagemap", 0, 0);
    if (fd < 0) return 0;
    for (uint32_t index = 0; index < PAGE_BITMAP_BYTES; ++index)
        ((volatile uint8_t *)bitmap)[index] = 0;
    int ok = protect_other_mappings(fd, bitmap, prepared);
    if (raw) {
        for (uint32_t word = 0; ok && word < 0xC0u / 4u; word += 4u) {
            if (raw[word] && raw[word + 1u])
                ok = visit_pages(fd, raw[word], raw[word + 1u], bitmap, 1, 0) >= 0;
        }
    }
    for (uint32_t word = 0; ok && word < 0xC0u / 4u; word += 4u) {
        if (word != 0x90u / 4u && word != 0xA0u / 4u && word != 0xB0u / 4u &&
            info[word] && info[word + 1u])
            ok = visit_pages(fd, info[word], info[word + 1u], bitmap, 1, 0) >= 0;
    }
    uint32_t private_bytes = 0;
    for (uint32_t index = 0; ok && index < 3u; ++index) {
        PreparedSegment *segment = &prepared[index];
        int aliases = visit_pages(fd, segment->segment.source, segment->map_bytes, bitmap, 0, 0);
        if (aliases < 0) { ok = 0; break; }
        if (aliases) {
            /* Only small shared thumbnails/previews may need private pages.
             * A large/shared main image refuses without any mutation.
             */
            if (index == 0u || segment->map_bytes > 0x20000u) { ok = 0; break; }
            private_bytes += segment->map_bytes;
            if (private_bytes > SMALL_COPY_LIMIT && *reserve_kib < NORMAL_LOW_KIB) *reserve_kib = NORMAL_LOW_KIB;
            if (!has_capture_memory(segment->map_bytes, *reserve_kib)) { ok = 0; break; }
            segment->scratch = allocate(0, segment->map_bytes);
            if (!segment->scratch) { ok = 0; break; }
            copy_bytes(segment->scratch, (const uint8_t *)segment->segment.source, segment->map_bytes);
        }
        /* Repeated PFNs inside a JPEG range would make forward compaction
         * overwrite its own unread input through another virtual page.
         */
        int repeated = visit_pages(fd, segment->segment.source, segment->map_bytes, bitmap, 1, 0);
        ok = repeated >= 0 && (aliases || !repeated);
    }
    syscall3(6, fd, 0, 0);
    return ok;
}

/* MAP_PRIVATE at the writer's existing JPEG virtual address breaks DMM physical
 * aliases while retaining the stock writer's address/ownership bookkeeping.
 * The stock unmap closes this private VMA through its existing lifetime.
 */
static int prepare_segment(uint32_t *info, uint32_t offset, uint32_t prefix,
                            PreparedSegment *prepared, uint32_t *raw, void *workspace) {
    uint32_t address = info[offset / 4u], size = info[offset / 4u + 1u];
    if (!address || address >= 0x60000000u || size < prefix + 16u || size > 0x2000000u ||
        (address & 4095u)) return -1;
    uint32_t page_bytes = (size + 4095u) & ~4095u;
    uint32_t map_bytes = offset == 0xA0u ? page_bytes : (size + 0x8000u) & ~0x7fffu;
    int error = segment_mapping_error(info, offset, map_bytes, raw);
    if (error && map_bytes != page_bytes) {
        /* A real main JPEG can end on the page immediately before its preview
         * inside one shared VMA. Optional 32 KiB padding must not claim that
         * preview. Recheck every protected range for the smaller mapping too.
         */
        map_bytes = page_bytes;
        error = segment_mapping_error(info, offset, map_bytes, raw);
    }
    if (error) return error;
    int ok = photo_scope_239_prepare_with_workspace((const uint8_t *)address, size, prefix,
                                                   offset == 0x90u ? 8u : 1u, &prepared->plan, workspace);
    const PhotoScope239LosslessResult *result = &prepared->plan.result;
    int failure = ok ? -9 : -7;
    if (ok && offset != 0xA0u) {
        const uint32_t *exif = (const uint32_t *)info[0];
        uint32_t dimension = offset == 0x90u ? 0x5Cu / 4u : 0x64u / 4u;
        ok = result->source_width == exif[dimension] && result->source_height == exif[dimension + 1u];
        if (!ok) failure = -8;
    }
    if (ok && result->bytes <= size) {
        prepared->scratch = 0;
        prepared->map_bytes = map_bytes;
        prepared->segment = (CroppedSegment){address, size, result->bytes, prefix, result->crop};
        return 1;
    }
    return failure;
}

static void release_prepared(PreparedSegment *prepared) {
    if (prepared->scratch) syscall3(91, (long)prepared->scratch, prepared->map_bytes, 0);
}

static void apply_info(uint32_t *info, const CroppedImage *image) {
    info[0x94 / 4] = image->segments[0].bytes;
    info[0xA4 / 4] = image->segments[1].bytes;
    info[0xB4 / 4] = image->segments[2].bytes;
}

static int matches_segments(const uint32_t *info, const CroppedImage *image) {
    for (uint32_t index = 0; index < 3u; ++index) {
        const CroppedSegment *segment = &image->segments[index];
        const uint32_t *entry = info + 0x90u / 4u + index * 4u;
        if (entry[0] != segment->source || (entry[1] != segment->old_bytes && entry[1] != segment->bytes))
            return 0;
    }
    return 1;
}

static int metadata_overlaps_raw(const uint32_t *info, const uint32_t *raw) {
    if (overlaps(info[0], 0x6Cu, (uint32_t)raw, 0xC0u)) return 1;
    if (!raw[0]) return 0;
    for (uint32_t word = 0; word < 0xC0u / 4u; word += 4u) {
        uint32_t address = raw[word], size = word ? raw[word + 1u] : 0x6Cu;
        if (!address || !size) continue;
        if (size > 0xffffffffu - address || overlaps(address, size, info[0], 0x6Cu)) return 1;
        for (uint32_t offset = 0x94u; offset <= 0xB4u; offset += 16u)
            if (overlaps(address, size, (uint32_t)info + offset, 4u)) return 1;
    }
    return 0;
}

#ifndef PHOTO_GUIDES_ONLY
/* Called by the register-preserving trampoline before the stock header builder. */
void photo_scope_239_before_header(uint32_t *info) {
    PhotoScopeState *state = ST;
#ifdef PHOTO_TRACE_ONCE
    PhotoTrace trace;
    trace.fd = -1;
    trace.slot = 0;
#endif
    if (!state->enabled && !state->completed) return;
    if (((uint32_t)info & 3u) || !mapping_contains((uint32_t)info, 0xCC8u, 1) ||
        (info[0] & 3u) || !mapping_contains(info[0], 0x6Cu, 1)) return;
#ifdef PHOTO_PARSE_ONLY
    if (__sync_lock_test_and_set(&state->busy, 1u)) return;
#else
    while (__sync_lock_test_and_set(&state->busy, 1u)) {
        uint32_t delay[2] = {0, 1000000u};
        syscall3(162, (long)delay, 0, 0);
    }
#endif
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
    uint32_t *raw = info + 0xC08u / 4u;
    if (metadata_overlaps_raw(info, raw)) goto fail;
    if (!raw[0]) raw = 0;
#ifndef PHOTO_PARSE_ONLY
    for (uint32_t index = 0; index < 8u; ++index) {
        const CroppedImage *image = &state->images[(state->next_image - 1u - index) & 7u];
        if (image->source_exif == info[0] && matches_segments(info, image) &&
            exif[0x5C / 4] == image->segments[0].crop.width &&
            exif[0x64 / 4] == image->segments[2].crop.width &&
            exif[0x68 / 4] == image->segments[2].crop.height &&
            exif[0x60 / 4] == image->segments[0].crop.height) {
            apply_info(info, image);
            __sync_lock_release(&state->busy);
            return;
        }
    }
#endif
    if (!state->enabled || (exif[0x5C / 4] == 1280u && exif[0x60 / 4] == 720u)) {
        __sync_lock_release(&state->busy);
        return;
    }
    if (exif[0x5C / 4] < 160u || exif[0x5C / 4] > 8192u || exif[0x60 / 4] > 8192u ||
        !info[0xA0 / 4] || info[0xA4 / 4] > 0x10000u) {
        __sync_lock_release(&state->busy);
        return;
    }
    uint32_t started = monotonic_ms(), phases[4] = {0, 0, 0, 0};
#ifdef PHOTO_TRACE_ONCE
    if (state->attempted) {
        __sync_lock_release(&state->busy);
        return;
    }
    state->attempted = 1;
    if (!trace_begin(&trace, started)) goto fail;
#endif
    uint8_t *workspace = take_workspace();
    int reserved = workspace != 0;
    uint32_t reserve_kib = reserved ? NORMAL_MIN_KIB * 2u : CAPTURE_RESERVE_KIB;
    if (reserved) {
        if (!has_capture_memory(0, reserve_kib)) {
            return_workspace(workspace);
            goto fail;
        }
    } else {
        workspace = new_workspace(CAPTURE_RESERVE_KIB);
        if (!workspace) goto fail;
    }
    PreparedSegment prepared[3];
    for (uint32_t index = 0; index < 3u; ++index) prepared[index].scratch = 0;
    uint32_t prepared_count = 0;
    for (uint32_t index = 0; index < 3u; ++index) {
#ifdef PHOTO_TRACE_ONCE
        if (index < 2u && !trace_record(&trace, 0)) break;
#endif
        int preparation = prepare_segment(info, 0x90u + index * 0x10u, index == 2u ? 0xA4u : 0u,
                                           &prepared[index], raw, workspace);
        phases[index] = monotonic_ms();
        if (preparation != 1) {
            log_event("prepare-failed\n", 15);
            log_number(index);
            log_number((uint32_t)-preparation);
#ifndef PHOTO_PARSE_ONLY
            log_number(info[0x90u / 4u + index * 4u]);
            log_number(info[0x94u / 4u + index * 4u]);
            save_failure_context(info, raw, index, (uint32_t)-preparation);
            if (raw) {
                for (uint32_t word = 0; word < 0xC0u / 4u; word += 4u) {
                    log_number(raw[word]);
                    log_number(raw[word + 1u]);
                }
            }
#endif
            break;
        }
        ++prepared_count;
    }
#ifndef PHOTO_PARSE_ONLY
#ifdef PHOTO_TRACE_ONCE
    if (prepared_count == 3u && !trace_record(&trace, 0)) prepared_count = 0;
#endif
    int aliases_checked = prepared_count == 3u && protect_physical_aliases(info, raw, prepared, workspace, &reserve_kib);
#ifdef PHOTO_TRACE_ONCE
    if (aliases_checked && !trace_record(&trace, 0)) aliases_checked = 0;
#endif
#endif
    if (reserved) return_workspace(workspace);
    else free_workspace(workspace);
#ifdef PHOTO_PARSE_ONLY
    if (prepared_count != 3u) goto fail;
    phases[3] = monotonic_ms();
    log_crop_timing(started, phases);
    log_event("parse-ok\n", 9);
#else
    uint32_t mapped_count = 0;
    if (aliases_checked && has_capture_memory(0, reserve_kib)) {
        for (uint32_t index = 0; index < 3u; ++index) {
            PreparedSegment *segment = &prepared[index];
            if (segment->scratch && (uint32_t)syscall6(163, (long)segment->scratch,
                          segment->map_bytes, segment->map_bytes, 3,
                          segment->segment.source, 0) != segment->segment.source) break;
            segment->scratch = 0;
            ++mapped_count;
        }
    }
    if (mapped_count != 3u) {
        for (uint32_t index = 0; index < 3u; ++index) release_prepared(&prepared[index]);
        phases[3] = monotonic_ms();
        log_crop_timing(started, phases);
        goto fail;
    }
#ifdef PHOTO_TRACE_ONCE
    trace_record(&trace, 0);
#endif
    CroppedImage *image = &state->images[state->next_image++ & 7u];
    image->source_exif = info[0];
    for (uint32_t index = 0; index < 3u; ++index) {
        PreparedSegment *segment = &prepared[index];
        /* All parsing, PFN checks and potentially failing allocations are
         * complete. Commit only consumes the already-proven small plan.
         */
        photo_scope_239_lossless_commit((uint8_t *)segment->segment.source, &segment->plan);
        /* The stock writer can include the reserved thumbnail/preview area,
         * beyond its shortened JPEG length. Leaving the old entropy there
         * inserts stray markers into the outer file. Match the former zeroed
         * private output, inside the fully checked owned mapping only.
         */
        uint8_t *payload = (uint8_t *)segment->segment.source;
        for (uint32_t byte = segment->segment.bytes; byte < segment->map_bytes; ++byte)
            payload[byte] = 0;
        image->segments[index] = segment->segment;
    }
    apply_info(info, image);
    exif[0x60 / 4] = image->segments[0].crop.height;
    exif[0x68 / 4] = image->segments[2].crop.height;
    ++state->completed;
#ifdef PHOTO_TRACE_ONCE
    trace_record(&trace, 0);
    trace_close(&trace);
#endif
    phases[3] = monotonic_ms();
    log_crop_timing(started, phases);
    log_event("jpeg-cropped\n", 13);
#endif
    __sync_lock_release(&state->busy);
    return;
fail:
#ifdef PHOTO_TRACE_ONCE
    trace_record(&trace, 1);
    trace_close(&trace);
#endif
    ++state->errors;
    log_event("crop-failed\n", 12);
    __sync_lock_release(&state->busy);
}
#endif

#ifdef PHOTO_AFTER_COMMIT
#include "photo_scope_239_after.h"
#endif

static void disable_photo(void) {
    ST->enabled = 0;
#ifdef PHOTO_AFTER_COMMIT
    scope_switch(SCOPE_GATE, 0u);
    scope_menu_close(0);
#endif
#ifndef PHOTO_GUIDES_ONLY
    free_workspace(take_workspace());
#endif
}

int photo_scope_239_on(int reason) {
#ifdef PHOTO_AFTER_COMMIT
    if ((uint32_t)reason > 3u) return scope_menu_request((const uint32_t *)reason);
#endif
    (void)reason;
    if (!supported_library("/usr/lib/libmpr.so", 12740352u, 0x68465095u) ||
        !supported_library("/usr/lib/libObj.so", 20860436u, 0xeb44c6e7u) ||
        !supported_library("/usr/lib/viewUnified2.so", 11530552u, 0xe6bfb74fu)) {
        disable_photo();
        log_event("unsupported-library\n", 20);
        return -1;
    }
#ifdef PHOTO_AFTER_COMMIT
    if (!scope_start_worker()) {
        __atomic_store_n(&ST->next_image, 1u, __ATOMIC_RELEASE);
        log_event("worker-unavailable\n", 19);
    }
    ST->enabled = 1;
    log_event("diag-copy\n", 10);
#elif defined(PHOTO_GUIDES_ONLY)
    ST->enabled = 1;
    log_event("diag-guides\n", 12);
#else
    uint8_t *workspace = take_workspace();
    if (!workspace && !ST->busy) workspace = new_workspace(NORMAL_LOW_KIB);
    ST->enabled = 1;
    if (workspace) return_workspace(workspace);
#ifdef PHOTO_PARSE_ONLY
    log_event("diag-parse\n", 11);
#elif defined(PHOTO_TRACE_ONCE)
    log_event("diag-trace\n", 11);
#endif
#endif
    photo_scope_239_guides_enable(1);
    log_event("enabled\n", 8);
    return 0;
}

int photo_scope_239_off(int reason) {
    (void)reason;
    disable_photo();
    photo_scope_239_guides_enable(0);
    log_event("disabled\n", 9);
    return 0;
}
