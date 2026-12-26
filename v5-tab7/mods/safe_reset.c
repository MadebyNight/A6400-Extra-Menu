/* safe_reset.c — Universal 2019/2021 SMOD v2 Tab 7 One-Click Safe Reset (SafeReset.mod)
 * for Sony ILCE-6400 (CXD90045 / FW 2.00).
 *
 * Submenu (1-item popup @ __smod_bss + 0):
 *   0 = 確認還原 (Execute safe factory reset of all mod states & RAM tables)
 *   1 = 取消     (Default, no-op)
 *
 * Actions performed ONLY when user explicitly selects "確認還原" (0):
 *   1. Stop Cine422 (via /tmp_bt/mods/cine_off.ptr if active) + umount2 any DCV bind-mounts.
 *   2. Stop DisplayCal keepalive & restore stock VPH LCD CCM (via dcal_off.ptr + vph_stock.bin fallback).
 *   3. Stop FilmSimLUT keepalive (via lut_poff.ptr if active) + fail-closed dual-rev stock ISP restore
 *      (EC/FC/A0/A1/B2, CC_TUNING=0xffff, RefAdr0=0).
 *   4. Remove all persistent /tmp/a6400-*.cfg config files and /tmp/a6400-boot.guard so next reboot
 *      starts 100% factory defaults (does NOT touch /etc/ld.so.preload, stock LTT fonts, or bundle).
 * Log: /tmp_bt/mods/safe_reset.log
 */
#include <stdint.h>

static const uint32_t EC_GAMMA_STOCK[96] = {
    0x980,0x1100,0x1780,0x1d00,0x2200,0x2680,0x2a80,0x2e00,0x3140,0x3480,0x3740,0x3a00,
    0x3c80,0x3ec0,0x4100,0x4340,0x4540,0x4700,0x4900,0x4ac0,0x4c80,0x4e00,0x4f80,0x5100,
    0x5280,0x5400,0x5540,0x5680,0x57c0,0x5900,0x5a40,0x5b80,0x5dc0,0x5fc0,0x61c0,0x63c0,
    0x6580,0x6740,0x6900,0x6ac0,0x6c40,0x6dc0,0x6f40,0x7080,0x7200,0x7340,0x7480,0x75c0,
    0x7a40,0x7e80,0x8240,0x8580,0x88c0,0x8bc0,0x8e80,0x9100,0x95c0,0x9a00,0x9dc0,0xa140,
    0xa480,0xa780,0xaa40,0xad00,0xb1c0,0xb600,0xba00,0xbd80,0xc0c0,0xc3c0,0xc680,0xc940,
    0xcbc0,0xce00,0xd040,0xd240,0xd440,0xd640,0xd800,0xd9c0,0xdb80,0xdd00,0xde80,0xe000,
    0xe180,0xe300,0xe440,0xe580,0xe580,0xe580,0xe580,0xe580,0xe580,0xe580,0xe580,0xe580
};
static const uint16_t FC_GAMMA_STOCK[96] = {
    9,24,40,57,73,90,107,124,139,153,168,183,195,208,222,235,
    246,258,268,279,290,302,314,326,336,346,357,368,380,389,398,407,
    422,441,458,473,485,499,513,525,537,549,561,572,583,593,604,615,
    630,649,667,683,699,713,727,740,752,764,774,784,793,801,809,817,
    829,843,857,870,882,893,902,910,918,925,932,938,945,950,955,959,
    966,977,985,993,1000,1006,1013,1019,1023,1023,1023,1023,1023,1023,1023,1023
};
static const int16_t COLOR_A0_STOCK[9] = {1241,-205,-12,62,1116,-154,30,-251,1245};
static const int16_t COLOR_A1_STOCK[9] = {1161,-205,68,43,1134,-153,16,-236,1243};
static const int16_t COLOR_B2_STOCK[9] = {1024,-88,88,51,1024,-51,48,-289,1264};

#define VPH_CCM_PAGE_PA   0xf3445000u
#define VPH_CCM_OFF       0x300u
#define STOCK_SNAP_MAGIC  0x56504853u /* "VPHS" */
#define CINE_CB_MAGIC     0x43343232u /* "C422" */
#define DCAL_CB_MAGIC     0x4443414Cu /* "DCAL" */
#include "lut_restore.h"

struct sr_bss {
    uint8_t  cfg_opt;   /* __smod_bss + 0: 0=Reset, 1=Cancel */
    uint8_t  pad[3];
    uint32_t run_cnt;
};
_Static_assert(sizeof(struct sr_bss) <= 32u, "sr_bss exceeds --bss 32");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define SR ((volatile struct sr_bss *)__smod_bss)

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

#ifdef HOST_TEST
long host_sc3(long n, long a, long b, long c);
long host_sc6(long n, long a, long b, long c, long d, long e, long f);
static long sc3(long n, long a, long b, long c) { return host_sc3(n, a, b, c); }
static long sc6(long n, long a, long b, long c, long d, long e, long f) {
    return host_sc6(n, a, b, c, d, e, f);
}
#define SR_DSB() __sync_synchronize()
#else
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
#define SR_DSB() __asm__ volatile("dsb" ::: "memory")
#endif

#include "stock_isp_matrix.h"

static int read_cb_ptr(const char *path, uint32_t want_magic, uint32_t *out_fn) {
    int fd = (int)sc3(5, (long)path, 0, 0);
    if (fd < 0) return 0;
    uint32_t rec[2] = {0u, 0u};
    long r = sc3(3, fd, (long)rec, 8);
    sc3(6, fd, 0, 0);
    if (r != 8 || rec[0] != want_magic || rec[1] < 0x00100000u) return 0;
    *out_fn = rec[1];
    return 1;
}

static long get_file_size(const char *path) {
    int fd = (int)sc3(5, (long)path, 0, 0);
    if (fd < 0) return -1;
    long sz = sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */);
    sc3(6, fd, 0, 0);
    return sz;
}

static int verify_fc_page(int fd, uint32_t fc_pa) {
    uint32_t base = fc_pa & ~0xfffu, off = fc_pa & 0xfffu;
    if (off + 96u * 2u > 4096u) return 0;
    long m = sc6(192, 0, 4096, 1 /* PROT_READ */, 1 /* MAP_SHARED */, fd, (long)(base >> 12));
    if ((uint32_t)m >= 0xfffff000u || m == 0) return 0;
    const volatile uint16_t *p = (const volatile uint16_t *)(m + off);
    int ok = 1, non_zero = 0;
    uint16_t prev = 0;
    for (int i = 0; i < 96; i++) {
        uint16_t v = p[i];
        if (v > 1023u) { ok = 0; break; }
        if (v > 0u) non_zero++;
        if (i >= 8 && v + 8u < prev) { ok = 0; break; }
        prev = v;
    }
    if (non_zero < 60 || p[95] < 400u) ok = 0;
    sc3(91, m, 4096, 0);
    return ok;
}

static int write_table(int fd, uint32_t pa, int n, int sz, const void *src) {
    uint32_t base = pa & ~0xfffu, off = pa & 0xfffu;
    if (off + (uint32_t)(n * sz) > 4096u) return 0;
    long m = sc6(192, 0, 4096, 3, 1, fd, (long)(base >> 12));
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
    SR_DSB();
    sc3(91, m, 4096, 0);
    return 1;
}

static int restore_stock_isp(int fd) {
    long lib_sz = get_file_size("/usr/lib/libObj.so");
    const struct isp_pa_set *pa = (const struct isp_pa_set *)0;
    if (lib_sz == 20862756L) pa = &PA_2021;
    else if (lib_sz == 20860436L) pa = &PA_2019;
    else return 0;

    if (!verify_fc_page(fd, pa->fc_gamma_pa)) return 0;
    int16_t a0[9], a1[9], b2[9];
    if (!load_persist_stock_mat(a0, a1, b2)) {
        for (int i = 0; i < 9; i++) {
            a0[i] = COLOR_A0_STOCK[i];
            a1[i] = COLOR_A1_STOCK[i];
            b2[i] = COLOR_B2_STOCK[i];
        }
    }
    int ok = 1;
    ok &= write_table(fd, pa->ec_gamma_pa, 96, 4, EC_GAMMA_STOCK);
    ok &= write_table(fd, pa->fc_gamma_pa, 96, 2, FC_GAMMA_STOCK);
    ok &= write_table(fd, pa->color_a0_pa, 9, 2, a0);
    ok &= write_table(fd, pa->color_a1_pa, 9, 2, a1);
    ok &= write_table(fd, pa->color_b2_pa, 9, 2, b2);

    uint16_t cc_off = 0xffffu;
    ok &= write_table(fd, pa->cc_tuning_pa, 1, 2, &cc_off);

    uint32_t base = pa->refadr0_pa & ~0xfffu, off = pa->refadr0_pa & 0xfffu;
    long m = sc6(192, 0, 8192, 3, 1, fd, (long)(base >> 12));
    if ((uint32_t)m < 0xfffff000u && m != 0) {
        volatile uint8_t *dst = (volatile uint8_t *)(m + off);
        for (int i = 0; i < 1215; i++) dst[i] = 0u;
        SR_DSB();
        sc3(91, m, 8192, 0);
    } else {
        ok = 0;
    }
    return ok;
}

/* Returns: 1 = restored & verified, 0 = failed, 2 = N/A (no VPH snapshot present). */
static int restore_vph_snap(int fd) {
    int sfd = (int)sc3(5, (long)"/tmp_bt/mods/vph_stock.bin", 0, 0);
    if (sfd < 0) return 2;
    uint32_t rec[7];
    long r = sc3(3, sfd, (long)rec, (long)sizeof(rec));
    sc3(6, sfd, 0, 0);
    if (r != (long)sizeof(rec) || rec[0] != STOCK_SNAP_MAGIC) return 0;
    if (fd < 0) return 0;
    long m = sc6(192, 0, 4096, 3, 1, fd, (long)(VPH_CCM_PAGE_PA >> 12));
    if ((uint32_t)m >= 0xfffff000u || m == 0) return 0;
    volatile uint32_t *reg = (volatile uint32_t *)(m + VPH_CCM_OFF);
    int ok = 0;
    if (reg[0] != 0xffffffffu || reg[5] != 0xffffffffu) {
        for (int i = 0; i < 6; i++) reg[i] = rec[i + 1];
        SR_DSB();
        ok = (reg[0] == rec[1] && (reg[5] & 1u) == (rec[6] & 1u)) ? 1 : 0;
    }
    sc3(91, m, 4096, 0);
    return ok;
}

/* Per-field codes: 1 = ok, 0 = fail, 2 = not applicable (inactive/no snapshot). */
static void write_reset_log(int cine_st, int vph_st, int isp_st, int lcb_st, int cfg_cnt) {
    char b[112];
    int n = 0;
    const char *p;
    if (isp_st == 1 && vph_st != 0) {
        p = "SAFE_RESET_OK cine=";
    } else if (isp_st == 1 || vph_st == 1 || cine_st == 1 || lcb_st == 1 || cfg_cnt > 0) {
        p = "SAFE_RESET_PARTIAL cine=";
    } else {
        p = "SAFE_RESET_FAIL cine=";
    }
    while (*p) b[n++] = *p++;
    b[n++] = (char)('0' + (cine_st & 3));
    p = " vph="; while (*p) b[n++] = *p++;
    b[n++] = (char)('0' + (vph_st & 3));
    p = " isp="; while (*p) b[n++] = *p++;
    b[n++] = (char)('0' + (isp_st & 3));
    p = " lcb="; while (*p) b[n++] = *p++;
    b[n++] = (char)('0' + (lcb_st & 3));
    p = " rm="; while (*p) b[n++] = *p++;
    int tens = 0, rem = cfg_cnt;
    if (rem < 0) rem = 0;
    while (rem >= 10 && tens < 9) { rem -= 10; tens++; }
    if (rem > 9) rem = 9;
    b[n++] = (char)('0' + tens);
    b[n++] = (char)('0' + rem);
    b[n++] = '\n';

    sc3(39 /* mkdir */, (long)"/tmp_bt/mods", 0755, 0);
    int fd = (int)sc3(5, (long)"/tmp_bt/mods/safe_reset.log", 0x241, 0644);
    if (fd >= 0) {
        sc3(4, fd, (long)b, n);
        sc3(6, fd, 0, 0);
    }
}

static int unlink_if_exists(const char *path) {
    return (sc3(10 /* unlink */, (long)path, 0, 0) == 0) ? 1 : 0;
}

__attribute__((section(".text.safe_reset_cfg"), used, visibility("default")))
void safe_reset_cfg(int reason) {
    (void)reason;
    if (SR->cfg_opt != 0u) return; /* 1 = Cancel */

    int reset_lock = (int)sc3(5, (long)LUT_RESET_LOCK_PATH, 0xc1 /* O_WRONLY|O_CREAT|O_EXCL */, 0644);
    if (reset_lock < 0) {
        write_reset_log(2, 2, 0, 2, 0);
        return;
    }
    sc3(6, reset_lock, 0, 0);

    int cine_st = 2, dcal_cb = 0, vph_st = 2, lcb_st = 2, isp_st = 0, cfg_cnt = 0;
    uint32_t fn = 0u;

    /* 1. Reset Cine422 + unmount any DCV bind-mounts */
    if (read_cb_ptr("/tmp_bt/mods/cine_off.ptr", CINE_CB_MAGIC, &fn)) {
        ((void (*)(int))(uintptr_t)fn)(4);
        cine_st = 1;
    }
    sc3(52 /* umount2 */, (long)"/usr/sabin/dcv_psf_table_movie.bin", 2, 0);
    sc3(52 /* umount2 */, (long)"/usr/sabin/dcv_psf_table_movie_4k.bin", 2, 0);
    sc3(52 /* umount2 */, (long)"/usr/sabin/dcv_psf_table_movie_bayer.bin", 2, 0);

    /* 2. Stop DisplayCal keepalive & restore stock VPH CCM */
    if (read_cb_ptr("/tmp_bt/mods/dcal_off.ptr", DCAL_CB_MAGIC, &fn)) {
        ((void (*)(void))(uintptr_t)fn)();
        dcal_cb = 1;
    }

    int delegated_isp = 0;
    int cb_fd = (int)sc3(5, (long)LUT_RESTORE_PATH, 0, 0);
    if (cb_fd >= 0) {
        delegated_isp = 1;
        lcb_st = 0;
        uint32_t rec[3];
        long n = sc3(3, cb_fd, (long)rec, sizeof(rec));
        sc3(6, cb_fd, 0, 0);
        if (n == (long)sizeof(rec) && rec[0] == LUT_RESTORE_MAGIC &&
            rec[2] >= 0x00100000u && (rec[2] & 1u)) {
#ifdef HOST_TEST
            extern int host_invoke_lut_reset(uint32_t fn);
            isp_st = host_invoke_lut_reset(rec[2]);
#else
            isp_st = ((int (*)(void))(uintptr_t)rec[2])();
#endif
            lcb_st = isp_st;
        } else if (n == 8 && rec[0] == LUT_RESTORE_MAGIC &&
                   rec[1] >= 0x00100000u && (rec[1] & 1u)) {
            ((void (*)(void))(uintptr_t)rec[1])();
            lcb_st = 1;
            delegated_isp = 0;
        }
    }

    int mem_fd = (int)sc3(5, (long)"/dev/mem", 0x101002 /* O_RDWR|O_SYNC */, 0);
    if (mem_fd < 0) mem_fd = (int)sc3(5, (long)"/dev/mem", 2, 0);
    if (mem_fd >= 0) {
        if (!delegated_isp) isp_st = restore_stock_isp(mem_fd);
        vph_st = restore_vph_snap(mem_fd);
        if (vph_st == 2 && dcal_cb) vph_st = 1;
        sc3(6, mem_fd, 0, 0);
    } else {
        /* If VPH snapshot exists or DisplayCal callback ran without /dev/mem verify, report fail */
        vph_st = restore_vph_snap(-1);
        if (vph_st == 2 && dcal_cb) vph_st = 0;
    }

    /* 4. Clear all persistent Tab 7 settings (never touches /etc/ld.so.preload or stock LTT fonts!) */
    cfg_cnt += unlink_if_exists("/tmp/a6400-lut.cfg");
    cfg_cnt += unlink_if_exists("/tmp/a6400-luthk.cfg");
    cfg_cnt += unlink_if_exists("/tmp/a6400-lcdcal.cfg");
    cfg_cnt += unlink_if_exists("/tmp/a6400-perf.cfg");
    cfg_cnt += unlink_if_exists("/tmp/a6400-lcd60.cfg");
    cfg_cnt += unlink_if_exists("/tmp/a6400-wifi5g.cfg");
    cfg_cnt += unlink_if_exists("/tmp/a6400-ss.cfg");
    cfg_cnt += unlink_if_exists("/tmp/a6400-pack.cfg");
    cfg_cnt += unlink_if_exists("/tmp/a6400-cine422.cfg");
    cfg_cnt += unlink_if_exists("/tmp/a6400-boot.guard");
    cfg_cnt += unlink_if_exists("/tmp_bt/mods/lut_pack.cfg");

    sc3(10 /* unlink */, (long)LUT_RESET_LOCK_PATH, 0, 0);
    SR->run_cnt++;
    write_reset_log(cine_st, vph_st, isp_st, lcb_st, cfg_cnt);
}
