/* reset_stock_isp.c — Standalone static ARM Linux utility to restore Sony ILCE-6400 (FW 2.00)
 * hardware ISP tables (EC/FC/A0/A1/B2/CC_TUNING/RefAdr0) to pure factory stock values.
 * Supports both 2019 (libObj 20,860,436 B) and 2021 (libObj 20,862,756 B) factory revisions.
 * Strict fail-closed: validates /usr/lib/libObj.so size and PROT_READ curve bounds before writing.
 */
#include <stdint.h>
#include "film_sim_tab7_data.h"

struct isp_pa_set {
    uint32_t ec_gamma_pa;
    uint32_t fc_gamma_pa;
    uint32_t color_a0_pa;
    uint32_t color_a1_pa;
    uint32_t color_b2_pa;
    uint32_t cc_tuning_pa;
    uint32_t refadr0_pa;
    uint32_t rev_tag;
};

static const struct isp_pa_set PA_2021 = {
    0x03e55330u, 0x03e8f154u, 0x0444a244u, 0x0444a256u, 0x0444b168u, 0x0444a19eu, 0x044acd27u, 2021u
};
static const struct isp_pa_set PA_2019 = {
    0x03e3e6ccu, 0x03e784f0u, 0x0442d968u, 0x0442d97au, 0x0442e88cu, 0x0442d8c2u, 0x04490025u, 2019u
};
static const struct isp_pa_set PA_A6100 = {
    0x03e3e8ccu, 0x03e786f0u, 0x0442d97cu, 0x0442d98eu, 0x0442e8a0u, 0x0442d8d6u, 0x04490039u, 0x6100u
};

static long sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static long sc6(long n, long a, long b, long c, long d, long e, long f) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}

#include "stock_isp_matrix.h"

static void write_str(int fd, const char *s) {
    long n = 0;
    while (s[n]) n++;
    sc3(4, fd, (long)s, n);
}

static long get_file_size(const char *path) {
    int fd = (int)sc3(5, (long)path, 0 /* O_RDONLY */, 0);
    if (fd < 0) return -1;
    long sz = sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */);
    sc3(6, fd, 0, 0);
    return sz;
}

static int verify_fc_page(int fd, uint32_t fc_pa) {
    uint32_t base = fc_pa & ~0xfffu, off = fc_pa & 0xfffu;
    if (off + 96u * 2u > 4096u) return 0;
    long m = sc6(192 /* mmap2 */, 0, 4096, 1 /* PROT_READ */, 1 /* MAP_SHARED */, fd, (long)(base >> 12));
    if ((uint32_t)m >= 0xfffff000u || m == 0) return 0;
    const volatile uint16_t *p = (const volatile uint16_t *)(m + off);
    int ok = 1;
    uint16_t prev = 0;
    int non_zero = 0;
    for (int i = 0; i < 96; i++) {
        uint16_t v = p[i];
        if (v > 1023u) { ok = 0; break; }
        if (v > 0u) non_zero++;
        if (i >= 8 && v + 8u < prev) { ok = 0; break; }
        prev = v;
    }
    if (non_zero < 60 || p[95] < 400u) ok = 0;
    sc3(91 /* munmap */, m, 4096, 0);
    return ok;
}

static int write_table(int fd, uint32_t pa, int n, int sz, const void *src) {
    uint32_t base = pa & ~0xfffu, off = pa & 0xfffu;
    if (off + (uint32_t)(n * sz) > 4096u) return 0;
    long m = sc6(192, 0, 4096, 3 /* PROT_READ|PROT_WRITE */, 1 /* MAP_SHARED */, fd, (long)(base >> 12));
    if ((uint32_t)m >= 0xfffff000u || m == 0) return 0;
    volatile uint8_t *dst = (volatile uint8_t *)(m + off);
    if (sz == 4) {
        const uint32_t *s32 = (const uint32_t *)src;
        for (int i = 0; i < n; i++) ((volatile uint32_t *)dst)[i] = s32[i];
    } else if (sz == 2) {
        const uint16_t *s16 = (const uint16_t *)src;
        for (int i = 0; i < n; i++) ((volatile uint16_t *)dst)[i] = s16[i];
    } else {
        const uint8_t *s8 = (const uint8_t *)src;
        for (int i = 0; i < n; i++) dst[i] = s8[i];
    }
    __asm__ volatile("dsb" ::: "memory");
    sc3(91, m, 4096, 0);
    return 1;
}

static int zero_refadr(int fd, const struct isp_pa_set *pa) {
    /* 1. Disable 3D LUT engine (Sony stock OFF value is uint16 0xffff, ON is 0x0000) */
    uint16_t cc_off = 0xffffu;
    if (!write_table(fd, pa->cc_tuning_pa, 1, 2, &cc_off)) return 0;
    if (pa->refadr0_pa == 0u) return 1;
    /* 2. Zero all 1,215 bytes of RefAdr0 (may span page boundary -> map 8192 bytes) */
    uint32_t base = pa->refadr0_pa & ~0xfffu, off = pa->refadr0_pa & 0xfffu;
    long m = sc6(192, 0, 8192, 3, 1, fd, (long)(base >> 12));
    if ((uint32_t)m >= 0xfffff000u || m == 0) return 0;
    volatile uint8_t *dst = (volatile uint8_t *)(m + off);
    for (int i = 0; i < 1215; i++) dst[i] = 0u;
    __asm__ volatile("dsb" ::: "memory");
    sc3(91, m, 8192, 0);
    return 1;
}

static uint32_t readback_fc32(int fd, uint32_t fc_pa) {
    uint32_t base = fc_pa & ~0xfffu, off = fc_pa & 0xfffu;
    long m = sc6(192, 0, 4096, 1, 1, fd, (long)(base >> 12));
    if ((uint32_t)m >= 0xfffff000u || m == 0) return 0xffffffffu;
    uint32_t v = ((const volatile uint16_t *)(m + off))[32];
    sc3(91, m, 4096, 0);
    return v;
}

__attribute__((noreturn)) void _start(void) {
    long lib_sz = get_file_size("/usr/lib/libObj.so");
    const struct isp_pa_set *pa = (const struct isp_pa_set *)0;
    if (lib_sz == 20862756L) {
        pa = &PA_2021;
    } else if (lib_sz == 20860436L) {
        pa = &PA_2019;
    } else if (lib_sz == 20864260L) {
        pa = &PA_A6100;
    } else {
        write_str(1, "ISP_RESET_SKIP unknown_libobj\n");
        sc3(1 /* exit */, 2, 0, 0);
    }

    int fd = (int)sc3(5, (long)"/dev/mem", 2 /* O_RDWR */, 0);
    if (fd < 0) {
        write_str(1, "ISP_RESET_ERR mem_open\n");
        sc3(1, 3, 0, 0);
    }

    if (!verify_fc_page(fd, pa->fc_gamma_pa)) {
        write_str(1, "ISP_RESET_SKIP fc_verify_fail\n");
        sc3(6, fd, 0, 0);
        sc3(1, 4, 0, 0);
    }

    int16_t a0[9], a1[9], b2[9];
    if (!load_persist_stock_mat(a0, a1, b2)) {
        for (int i = 0; i < 9; i++) {
            a0[i] = COLOR_A0_STOCK[i];
            a1[i] = COLOR_A1_STOCK[i];
            b2[i] = COLOR_B2_STOCK[i];
        }
    }
    int ok = write_table(fd, pa->ec_gamma_pa, 96, 4, EC_GAMMA_STOCK);
    ok &= write_table(fd, pa->fc_gamma_pa, 96, 2, FC_GAMMA_STOCK);
    ok &= write_table(fd, pa->color_a0_pa, 9, 2, a0);
    ok &= write_table(fd, pa->color_a1_pa, 9, 2, a1);
    ok &= write_table(fd, pa->color_b2_pa, 9, 2, b2);
    ok &= zero_refadr(fd, pa);

    uint32_t got = readback_fc32(fd, pa->fc_gamma_pa);
    sc3(6, fd, 0, 0);

    if (ok && got == FC_GAMMA_STOCK[32]) {
        if (pa->rev_tag == 0x6100u) {
            write_str(1, "ISP_RESET_OK rev=a6100 fc32=422 refadr=0\n");
        } else {
            write_str(1, pa->rev_tag == 2021u ? "ISP_RESET_OK rev=2021 fc32=422 refadr=0\n"
                                              : "ISP_RESET_OK rev=2019 fc32=422 refadr=0\n");
        }
        sc3(1, 0, 0, 0);
    } else {
        write_str(1, "ISP_RESET_ERR readback_mismatch\n");
        sc3(1, 5, 0, 0);
    }
    for (;;) {}
}
