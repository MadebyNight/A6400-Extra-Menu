/* Isolated, read-only JPEG codec benchmark. Does not attach to im.elf, write
 * files or install modules. Device/file identity and extent must be verified
 * by the operator immediately before execution. Output remains anonymous RAM.
 */
#include "../../v5-tab7/mods/photo_scope_239_lossless.h"

static long call3(long number, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = number;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static long call6(long number, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = number;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}

static void finish(int code) {
    call3(1, code, 0, 0);
    for (;;) {}
}

static void require(int ok) {
    if (!ok) {
        call3(4, 1, (long)"BENCH_FAIL\n", 11);
        finish(1);
    }
}

static uint32_t decimal(const char *text) {
    uint32_t value = 0;
    require(text && *text);
    while (*text) {
        require(*text >= '0' && *text <= '9');
        uint32_t digit = (uint32_t)(*text++ - '0');
        require(value < 429496729u || (value == 429496729u && digit <= 5u));
        value = value * 10u + digit;
    }
    return value;
}

static uint32_t fnv1a(const uint8_t *data, uint32_t size) {
    uint32_t hash = 0x811C9DC5u;
    for (uint32_t index = 0; index < size; ++index) hash = (hash ^ data[index]) * 0x01000193u;
    return hash;
}

static void clocks(uint32_t times[4]) {
    require(call3(263, 1, (long)times, 0) == 0);
    require(call3(263, 3, (long)(times + 2), 0) == 0);
}

static uint32_t elapsed(const uint32_t before[2], const uint32_t after[2]) {
    uint32_t seconds = after[0] - before[0];
    uint32_t nanos = after[1];
    if (nanos < before[1]) { --seconds; nanos += 1000000000u; }
    return seconds * 1000u + (nanos - before[1]) / 1000000u;
}

void benchmark_main(uint32_t *stack) {
    require(stack[0] == 4u);
    /* Independent process only: bound both wall time and CPU, and let the
     * firmware's normal threads keep their scheduling preference.
     */
    uint32_t timer[4] = {0, 0, 90u, 0};
    uint32_t cpu_limit[2] = {60u, 65u};
    require(call3(104, 0, (long)timer, 0) == 0);
    require(call3(75, 0, (long)cpu_limit, 0) == 0);
    require(call3(97, 0, 0, 10) == 0);
    const char *path = (const char *)stack[2];
    uint32_t offset = decimal((const char *)stack[3]);
    uint32_t size = decimal((const char *)stack[4]);
    require(!(offset & 511u) && size >= 16u && size <= 0x2000000u);
    long fd = call3(5, (long)path, 0, 0); /* O_RDONLY only. */
    require(fd >= 0);
    uint64_t seek;
    require(call6(140, fd, 0, offset, (long)&seek, 0, 0) == 0 && seek == offset);
    uint32_t pages = (size + 8191u) & ~4095u;
    uint8_t *memory = (uint8_t *)call6(192, 0, pages * 2u, 3, 0x8022, -1, 0);
    require((uint32_t)memory < 0xFFFFF000u && memory != 0);
    uint32_t done = 0;
    while (done < size) {
        uint32_t chunk = size - done;
        if (chunk > 65536u) chunk = 65536u;
        long count = call3(3, fd, (long)(memory + done), chunk);
        if (count == -4) continue;
        require(count > 0 && (uint32_t)count <= chunk);
        done += (uint32_t)count;
    }
    call3(6, fd, 0, 0);
    uint32_t input_hash = fnv1a(memory, size), before[4], after[4];
    PhotoScope239LosslessResult result;
    clocks(before);
    int ok = photo_scope_239_lossless(memory, size, 0, memory + pages, pages, 8, &result);
    clocks(after);
    require(ok && fnv1a(memory, size) == input_hash);
    uint32_t values[9] = {size, input_hash, result.bytes, fnv1a(memory + pages, result.bytes),
                          result.crop.width, result.crop.height, elapsed(before, after),
                          elapsed(before + 2, after + 2), pages * 2u};
    char text[87];
    text[0] = 'B'; text[1] = 'E'; text[2] = 'N';
    text[3] = 'C'; text[4] = 'H'; text[5] = '\n';
    for (uint32_t index = 0; index < 9u; ++index) {
        for (uint32_t digit = 0; digit < 8u; ++digit) {
            uint32_t nibble = (values[index] >> (28u - digit * 4u)) & 15u;
            text[6u + index * 9u + digit] = (char)(nibble < 10u ? '0' + nibble : 'a' + nibble - 10u);
        }
        text[14u + index * 9u] = '\n';
    }
    require(call3(91, (long)memory, pages * 2u, 0) == 0);
    require(call3(4, 1, (long)text, sizeof(text)) == sizeof(text));
    finish(0);
}

__asm__(".global _start\n_start:\nmov r0, sp\nb benchmark_main\n");
