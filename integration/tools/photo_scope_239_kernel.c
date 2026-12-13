/* Isolated ARM Linux validation process. Never attaches to im.elf. */
#include "../../v5-tab7/mods/photo_scope_239.c"

uint8_t __smod_bss[8192] __attribute__((aligned(16)));
static uint8_t data[65536];
static uint8_t originals[3][65536];
void photo_scope_239_guides_enable(int enabled) { (void)enabled; }
void photo_scope_239_original_header(void) {}

static void require(int ok, const char *message, uint32_t bytes) {
    if (!ok) {
        syscall3(4, 1, (long)"KERNEL_FAIL ", 12);
        syscall3(4, 1, (long)message, bytes);
        syscall3(1, 1, 0, 0);
    }
}
#define REQUIRE(ok, text) require((ok), text "\n", sizeof(text))

static uint32_t decimal(const char *text) {
    uint32_t value = 0;
    while (*text >= '0' && *text <= '9') value = value * 10u + (uint32_t)(*text++ - '0');
    return value;
}

static uint32_t mapped_pages(void) {
    long fd = syscall3(5, (long)"/proc/self/statm", 0, 0);
    REQUIRE(fd >= 0, "statm open");
    char text[128];
    long count = syscall3(3, fd, (long)text, sizeof(text) - 1);
    syscall3(6, fd, 0, 0);
    REQUIRE(count > 0, "statm read");
    text[count] = 0;
    return decimal(text);
}

void kernel_main(uint32_t *stack) {
    REQUIRE(stack[0] == 3, "arguments");
    long fd = syscall3(5, stack[2], 0, 0);
    REQUIRE(fd >= 0, "input");
    long length = syscall3(3, fd, (long)data, sizeof(data));
    syscall3(6, fd, 0, 0);
    REQUIRE(length > 16 && (uint32_t)length < sizeof(data), "jpeg size");
    uint32_t *info = allocate(0, 0x2000);
    REQUIRE(info != 0, "info mmap");
    uint32_t *exif = info + 0x400;
    info[0] = (uint32_t)exif;
    exif[0x5C / 4] = exif[0x64 / 4] = 160;
    exif[0x60 / 4] = exif[0x68 / 4] = 120;
    uint32_t sizes[3] = {(uint32_t)length, (uint32_t)length, (uint32_t)length + 164u};
    unsigned budget = decimal((const char *)stack[3]);
    long shared_fd = -1;
    uint8_t *raw_alias = 0;
    if (budget == 998u || budget == 997u) {
        shared_fd = syscall3(5, (long)"/tmp_bt/photo-kernel-shared.bin", 0x242, 0600);
        REQUIRE(shared_fd >= 0, "shared backing open");
        REQUIRE(syscall3(93, shared_fd, 0x10000, 0) == 0, "shared backing size");
    }
    for (unsigned i = 0; i < 3; ++i) {
        int shared = (budget == 998u && i == 1u) || (budget == 997u && i == 0u);
        uint8_t *address = shared ? (uint8_t *)syscall6(192, 0, 0x10000, 3, 0x8001, shared_fd, 0) :
                                   allocate(0, 0x10000);
        REQUIRE(address != 0 && (uint32_t)address < 0x60000000u, "source mmap");
        for (unsigned j = 0; j < 0x10000; ++j) address[j] = 0x5A;
        copy_bytes(address + (i == 2 ? 164 : 0), data, (uint32_t)length);
        info[(0x90 + i * 16) / 4] = (uint32_t)address;
        info[(0x94 + i * 16) / 4] = sizes[i];
        copy_bytes(originals[i], address, 0x10000);
        if (shared) {
            raw_alias = (uint8_t *)syscall6(192, 0, 0x10000, 3, 0x8001, shared_fd, 0);
            REQUIRE(raw_alias != 0 && (uint32_t)raw_alias < 0x60000000u, "shared alias mmap");
            REQUIRE(raw_alias[0] == address[0], "shared alias readable");
            uint32_t *raw = info + 0xC08u / 4u;
            raw[0] = (uint32_t)(info + 0x500);
            raw[0xB0u / 4u] = (uint32_t)raw_alias;
            raw[0xB4u / 4u] = (uint32_t)length;
        }
    }
    if (shared_fd >= 0) syscall3(6, shared_fd, 0, 0);
    if (budget == 995u) {
        uint32_t baseline = mapped_pages();
        ST->enabled = 1;
        uint8_t *reserved = new_workspace(NORMAL_LOW_KIB);
        REQUIRE(reserved != 0, "initial workspace reserve");
        return_workspace(reserved);
        REQUIRE(mapped_pages() == baseline + PAGE_BITMAP_BYTES / 4096u, "reserved once");
        uint32_t limit[2] = {mapped_pages() * 4096u, 0xffffffffu};
        REQUIRE(syscall3(75, 9, (long)limit, 0) == 0, "no extra virtual space");
        for (uint32_t shot = 0; shot < 12u; ++shot) {
            exif[0x60 / 4] = exif[0x68 / 4] = 120;
            for (uint32_t index = 0; index < 3u; ++index) {
                info[(0x94u + index * 16u) / 4u] = sizes[index];
                uint8_t *address = (uint8_t *)info[(0x90u + index * 16u) / 4u];
                copy_bytes(address, originals[index], 0x10000);
            }
            photo_scope_239_before_header(info);
            REQUIRE(ST->completed == shot + 1u && ST->errors == 0 && exif[0x60 / 4] == 64,
                    "reused workspace crop");
            REQUIRE(ST->idle_workspace == reserved, "workspace returned");
        }
        uint8_t *borrowed = take_workspace();
        photo_scope_239_off(0);
        REQUIRE(mapped_pages() > baseline, "active workspace retained");
        return_workspace(borrowed);
        REQUIRE(!ST->idle_workspace && mapped_pages() == baseline, "workspace released after OFF");
        syscall3(4, 1, (long)"KERNEL_OK\n", 10);
        syscall3(1, 0, 0, 0);
    }
    uint8_t *pressure = allocate(0, 8u << 20);
    REQUIRE(pressure != 0, "pressure mmap");
    for (unsigned i = 0; i < (8u << 20); ++i) pressure[i] = 0xA5;
    uint32_t pressure_bytes = 8u << 20;
    if (budget == 996u) {
        uint32_t free_kib = capture_free_kib();
        for (uint32_t step = 0; free_kib > CAPTURE_RESERVE_KIB && step < 96u; ++step) {
            uint8_t *extra = allocate(0, 65536u);
            REQUIRE(extra != 0, "additional pressure");
            for (uint32_t offset = 0; offset < 65536u; offset += 4096u) extra[offset] = 0xA5;
            free_kib = capture_free_kib();
        }
        REQUIRE(free_kib && free_kib < CAPTURE_RESERVE_KIB + PAGE_BITMAP_BYTES / 1024u,
                "low memory precondition");
    } else {
        if (capture_free_kib() < CAPTURE_RESERVE_KIB + 384u) {
            pressure_bytes = 4u << 20;
            REQUIRE(syscall3(91, (long)(pressure + pressure_bytes), pressure_bytes, 0) == 0,
                    "release pressure margin");
            syscall3(4, 1, (long)"PRESSURE_4M\n", 12);
        }
        REQUIRE(capture_free_kib() >= CAPTURE_RESERVE_KIB + PAGE_BITMAP_BYTES / 1024u,
                "normal memory precondition");
    }
    uint32_t before_pages = mapped_pages();
    if (budget < 996u) {
        uint32_t limit[2] = {before_pages * 4096u + budget * 65536u, 0xffffffffu};
        REQUIRE(syscall3(75, 9, (long)limit, 0) == 0, "rlimit");
    }
    ST->enabled = 1;
    photo_scope_239_before_header(info);
    REQUIRE(ST->memory_samples > 0, "capture memory sampled");
    if (budget == 999u || budget == 998u || budget == 2u) {
        REQUIRE(ST->completed == 1 && ST->errors == 0, "crop success");
        REQUIRE(exif[0x60 / 4] == 64, "cropped height");
        for (unsigned i = 0; i < 3; ++i) {
            const uint8_t *address = (const uint8_t *)info[(0x90 + i * 16) / 4];
            unsigned end = i == 1 ? (sizes[i] + 4095u) & ~4095u :
                                   (sizes[i] + 0x8000u) & ~0x7fffu;
            for (unsigned j = info[(0x94 + i * 16) / 4]; j < end; ++j)
                REQUIRE(address[j] == 0, "discarded entropy and padding zeroed");
        }
    } else {
        REQUIRE(ST->completed == 0 && ST->errors == 1, "failure returned");
        REQUIRE(exif[0x60 / 4] == 120, "exif restored");
        for (unsigned i = 0; i < 3; ++i) {
            REQUIRE(info[(0x94 + i * 16) / 4] == sizes[i], "size restored");
            const uint8_t *address = (const uint8_t *)info[(0x90 + i * 16) / 4];
            for (unsigned j = 0; j < 0x10000; ++j)
                REQUIRE(address[j] == originals[i][j], "payload and padding restored");
        }
    }
    if (raw_alias) {
        unsigned index = budget == 998u ? 1u : 0u;
        for (unsigned j = 0; j < 0x10000; ++j)
            REQUIRE(raw_alias[j] == originals[index][j], "physical RAW alias unchanged");
    }
    REQUIRE(mapped_pages() == before_pages, "temporary mapping leak");
    REQUIRE(pressure[0] == 0xA5 && pressure[pressure_bytes - 1] == 0xA5, "pressure intact");
    syscall3(4, 1, (long)"KERNEL_OK\n", 10);
    syscall3(1, 0, 0, 0);
}

__asm__(".global _start\n_start:\nmov r0, sp\nb kernel_main\n");
