/* display_cal.c — Universal 2019/2021 SMOD v2 RAM-only VPH Rear LCD Color Calibration
 * for Sony ILCE-6400 (CXD90045 / FW 2.00).
 *
 * Modifies ONLY the CXD90045 VPH panel output 3x3 CCM hardware MMIO (0xF3445300..0xF3445314,
 * verified in E0812 / av-cam.bin 0x63a27368..0x63a27402).
 * ZERO impact on captured JPG, RAW (.ARW), Movie (.MP4), HDMI output, or Backup.bin / CamShadow!
 *
 * Submenu (SMNU, 1 item @ __smod_bss + 0, matching core.bin popup convention where LAST opt = OFF):
 *   0 = Apple P3 去綠 (De-green Sony LCD to match iPhone/Mac P3 warm-neutral viewing)
 *   1 = D65 標準中性 (Clean neutral white point, removes green cast)
 *   2 = 暖調電影屏   (Warm studio reference preview)
 *   3 = 戶外鮮豔     (+14% LCD-only saturation boost for sunny outdoor viewing)
 *   4 = 原廠預設     (Stock OFF, restores exact boot-time VPH CCM snapshot from /tmp_bt/mods/vph_stock.bin)
 *
 * Persists user choice in /tmp/a6400-lcdcal.cfg (format v2, default 4 = Stock OFF until user selects).
 */
#include <stdint.h>

#define VPH_CCM_PAGE_PA   0xf3445000u
#define VPH_CCM_OFF       0x300u
#define DCAL_OFF          4u
#define PERSIST_CFG       "/tmp/a6400-lcdcal.cfg"
#define STOCK_SNAP_PATH   "/tmp_bt/mods/vph_stock.bin"
#define STOCK_SNAP_MAGIC  0x56504853u /* "VPHS" */
#define LOG_PATH          "/tmp_bt/mods/display_cal.log"

struct dcal_state {
    uint8_t  cfg_preset;      /* offset 0: SMNU written by core.bin (0..3 calibrated, 4=Stock OFF) */
    uint8_t  stock_saved;
    uint8_t  active_preset;   /* 0..3 active, 4=OFF */
    uint8_t  pad0;
    volatile uint32_t worker_started;
    volatile uint32_t worker_alive;
    volatile uint32_t stop_worker;
    volatile uint32_t lock;
    uint32_t libobj_base;
    uint32_t rearm_cnt;
    uint32_t stock_regs[6];   /* pristine boot-time snapshot of 0xF3445300..0xF3445314 */
    uint32_t want_regs[6];    /* desired masked register values */
};

_Static_assert(sizeof(struct dcal_state) <= 128u, "dcal_state exceeds --bss 128");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden")));
#define DC ((volatile struct dcal_state *)__smod_bss)

/* 4 calibrated presets x 9 signed Q2.9 coefficients (512 = 1.0, 11-bit two's complement in hardware) */
static const int16_t PRESET_CCM[4][9] = {
    /* 0: Apple P3 去綠 (-4.5% G, +3.5% R, +3% B + subtle chroma separation) */
    { 530,  -8,  -5,   -5, 489,  -3,   -5,  -8, 527 },
    /* 1: D65 標準中性 (pure neutral de-greening) */
    { 525,   0,   0,    0, 486,   0,    0,   0, 522 },
    /* 2: 暖調電影屏 (warm reference monitor) */
    { 540,  -5,   0,    0, 497,   0,    0,   0, 484 },
    /* 3: 戶外鮮豔 (+14% Rec.709 saturation on LCD only) */
    { 568, -51,  -5,  -15, 532,  -5,  -15, -51, 579 },
};

#ifdef HOST_TEST
long host_sc3(long n, long a, long b, long c);
long host_sc6(long n, long a, long b, long c, long d, long e, long f);
int host_spawn_worker(void *(*entry)(void *));
static long sc3(long n, long a, long b, long c) { return host_sc3(n, a, b, c); }
static long sc6(long n, long a, long b, long c, long d, long e, long f) {
    return host_sc6(n, a, b, c, d, e, f);
}
#define DCAL_DSB() __sync_synchronize()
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
#define DCAL_DSB() __asm__ volatile("dsb" ::: "memory")
#endif

static void dcal_msleep(uint32_t ms) {
    struct { long tv_sec; long tv_nsec; } ts;
    ts.tv_sec = 0;
    ts.tv_nsec = (long)ms * 1000000L;
    sc3(162 /* __NR_nanosleep */, (long)&ts, 0, 0);
}

static int str_has_sub(const char *s, const char *sub) {
    for (int i = 0; s[i]; i++) {
        int j = 0;
        while (sub[j] && s[i + j] == sub[j]) j++;
        if (!sub[j]) return 1;
    }
    return 0;
}

static uint32_t resolve_libobj_base(volatile struct dcal_state *s) {
    if (s->libobj_base != 0u) return s->libobj_base;
    int fd = (int)sc3(5, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return 0u;
    char buf[512], line[200];
    uint32_t len = 0u, found = 0u;
    long got;
    while ((got = sc3(3, fd, (long)buf, (long)sizeof(buf))) > 0) {
        for (long k = 0; k < got; k++) {
            char ch = buf[k];
            if (ch != '\n') { if (len + 1u < sizeof(line)) line[len++] = ch; continue; }
            line[len] = 0;
            if (str_has_sub(line, "libObj.so")) {
                uint32_t addr = 0u;
                for (uint32_t i = 0; i < len && line[i] != '-'; i++) {
                    char h = line[i];
                    uint32_t d;
                    if (h >= '0' && h <= '9') d = (uint32_t)(h - '0');
                    else if (h >= 'a' && h <= 'f') d = (uint32_t)(h - 'a' + 10);
                    else if (h >= 'A' && h <= 'F') d = (uint32_t)(h - 'A' + 10);
                    else break;
                    addr = (addr << 4) | d;
                }
                if (addr != 0u) { found = addr; break; }
            }
            len = 0u;
        }
        if (found != 0u) break;
    }
    sc3(6, fd, 0, 0);
    if (found != 0u) s->libobj_base = found;
    return found;
}

static int open_dev_mem(void) {
    /* Try O_RDWR | O_SYNC (0x101002 on ARM Linux) for uncached peripheral MMIO, fallback O_RDWR */
    int fd = (int)sc3(5, (long)"/dev/mem", 0x101002, 0);
    if (fd < 0) fd = (int)sc3(5, (long)"/dev/mem", 2, 0);
    return fd;
}

static uint32_t pack_pair_11(uint32_t orig, int16_t hi11, int16_t lo11) {
    uint32_t keep = orig & ~((0x7ffu << 16) | 0x7ffu);
    return keep | (((uint32_t)(hi11 & 0x7ff)) << 16) | ((uint32_t)(lo11 & 0x7ff));
}

static uint32_t pack_lo_11(uint32_t orig, int16_t lo11) {
    return (orig & ~0x7ffu) | ((uint32_t)(lo11 & 0x7ff));
}

static void save_persist(uint8_t idx) {
    if (idx > DCAL_OFF) idx = DCAL_OFF;
    uint8_t b[16];
    for (int i = 0; i < 16; i++) b[i] = 0u;
    b[0] = 'V'; b[1] = 'P'; b[2] = 'H'; b[3] = 'C';
    b[4] = 2u; /* v2: 0..3 calibrated, 4=Stock OFF */
    b[5] = idx;
    b[6] = (uint8_t)(idx ^ 0x5au);
    int fd = (int)sc3(5, (long)PERSIST_CFG, 0x241, 0644);
    if (fd >= 0) {
        sc3(4, fd, (long)b, 16);
        sc3(6, fd, 0, 0);
    }
}

static int load_persist(uint8_t *out_idx) {
    int fd = (int)sc3(5, (long)PERSIST_CFG, 0, 0);
    if (fd < 0) return 0;
    uint8_t b[16];
    long r = sc3(3, fd, (long)b, 16);
    sc3(6, fd, 0, 0);
    if (r < 7 || b[0] != 'V' || b[1] != 'P' || b[2] != 'H' || b[3] != 'C' || b[4] != 2u) return 0;
    if (b[5] > DCAL_OFF || b[6] != (uint8_t)(b[5] ^ 0x5au)) return 0;
    *out_idx = b[5];
    return 1;
}

static int load_stock_snap(volatile struct dcal_state *s) {
    int fd = (int)sc3(5, (long)STOCK_SNAP_PATH, 0, 0);
    if (fd < 0) return 0;
    uint32_t rec[7];
    long r = sc3(3, fd, (long)rec, (long)sizeof(rec));
    sc3(6, fd, 0, 0);
    if (r != (long)sizeof(rec) || rec[0] != STOCK_SNAP_MAGIC) return 0;
    for (int i = 0; i < 6; i++) s->stock_regs[i] = rec[i + 1];
    s->stock_saved = 1u;
    return 1;
}

static void save_stock_snap(const volatile struct dcal_state *s) {
    uint32_t rec[7];
    rec[0] = STOCK_SNAP_MAGIC;
    for (int i = 0; i < 6; i++) rec[i + 1] = s->stock_regs[i];
    int fd = (int)sc3(5, (long)STOCK_SNAP_PATH, 0x241, 0644);
    if (fd >= 0) {
        sc3(4, fd, (long)rec, (long)sizeof(rec));
        sc3(6, fd, 0, 0);
    }
}

static char *put_str(char *dst, const char *s) {
    while (*s) *dst++ = *s++;
    return dst;
}

static char *put_hex(char *dst, uint32_t v) {
    for (int i = 28; i >= 0; i -= 4) {
        uint32_t nib = (v >> i) & 0xfu;
        *dst++ = (char)(nib < 10u ? ('0' + nib) : ('a' + nib - 10u));
    }
    return dst;
}

static void write_log(const char *tag, uint8_t preset, uint32_t r0, uint32_t rearm) {
    char buf[128];
    char *p = buf;
    p = put_str(p, tag);
    p = put_str(p, " p=");
    *p++ = (char)('0' + (preset & 7u));
    p = put_str(p, " r0=0x"); p = put_hex(p, r0);
    p = put_str(p, " rearm=0x"); p = put_hex(p, rearm);
    *p++ = '\n';
    int fd = (int)sc3(5, (long)LOG_PATH, 0x241, 0644);
    if (fd >= 0) {
        sc3(4, fd, (long)buf, (long)(p - buf));
        sc3(6, fd, 0, 0);
    }
}

static int apply_vph_ccm(volatile struct dcal_state *s, uint8_t preset) {
    if (preset > DCAL_OFF) preset = DCAL_OFF;
    while (__sync_lock_test_and_set(&s->lock, 1u)) dcal_msleep(1u);
    int fd = open_dev_mem();
    if (fd < 0) {
        __sync_lock_release(&s->lock);
        return -1;
    }
    long m = sc6(192, 0, 4096, 3 /* PROT_READ|PROT_WRITE */, 1 /* MAP_SHARED */, fd, (long)(VPH_CCM_PAGE_PA >> 12));
    if ((uint32_t)m >= 0xfffff000u || m == 0) {
        sc3(6, fd, 0, 0);
        __sync_lock_release(&s->lock);
        return -2;
    }
    volatile uint32_t *reg = (volatile uint32_t *)(m + VPH_CCM_OFF);
    /* Fail-closed bus check: reject 0xFFFFFFFF dead-bus readback */
    uint32_t probe0 = reg[0];
    uint32_t probe5 = reg[5];
    if (probe0 == 0xffffffffu && probe5 == 0xffffffffu) {
        sc3(91, m, 4096, 0);
        sc3(6, fd, 0, 0);
        __sync_lock_release(&s->lock);
        return -3;
    }
    if (!s->stock_saved && !load_stock_snap(s)) {
        for (int i = 0; i < 6; i++) s->stock_regs[i] = reg[i];
        s->stock_saved = 1u;
        save_stock_snap(s);
    }
    if (preset == DCAL_OFF) {
        s->active_preset = DCAL_OFF;
        for (int i = 0; i < 6; i++) reg[i] = s->stock_regs[i];
        DCAL_DSB();
    } else {
        const int16_t *c = PRESET_CCM[preset];
        uint32_t w[6];
        w[0] = pack_pair_11(s->stock_regs[0], c[0], c[1]);
        w[1] = pack_pair_11(s->stock_regs[1], c[2], c[3]);
        w[2] = pack_pair_11(s->stock_regs[2], c[4], c[5]);
        w[3] = pack_pair_11(s->stock_regs[3], c[6], c[7]);
        w[4] = pack_lo_11(s->stock_regs[4], c[8]);
        w[5] = (s->stock_regs[5] & ~1u) | 1u; /* CCM enable bit 0 = 1 */
        for (int i = 0; i < 6; i++) {
            s->want_regs[i] = w[i];
            reg[i] = w[i];
        }
        DCAL_DSB();
        s->active_preset = preset;
    }
    uint32_t rb0 = reg[0];
    sc3(91, m, 4096, 0);
    sc3(6, fd, 0, 0);
    __sync_lock_release(&s->lock);
    write_log("dcal_apply", preset, rb0, s->rearm_cnt);
    return 0;
}

static void *dcal_keepalive_thread(void *arg) {
    (void)arg;
    volatile struct dcal_state *s = DC;
    __atomic_store_n(&s->worker_alive, 1u, __ATOMIC_RELEASE);
    for (;;) {
        for (int t = 0; t < 5; t++) {
            if (__atomic_load_n(&s->stop_worker, __ATOMIC_ACQUIRE)) goto exit_worker;
            dcal_msleep(30u);
        }
        if (__atomic_load_n(&s->stop_worker, __ATOMIC_ACQUIRE)) break;
        if (s->active_preset >= DCAL_OFF || !s->stock_saved) continue;
        if (__sync_lock_test_and_set(&s->lock, 1u)) continue;
        if (!__atomic_load_n(&s->stop_worker, __ATOMIC_ACQUIRE) &&
            s->active_preset < DCAL_OFF && s->stock_saved) {
            int fd = open_dev_mem();
            if (fd >= 0) {
                long m = sc6(192, 0, 4096, 3, 1, fd, (long)(VPH_CCM_PAGE_PA >> 12));
                if ((uint32_t)m < 0xfffff000u && m != 0) {
                    volatile uint32_t *reg = (volatile uint32_t *)(m + VPH_CCM_OFF);
                    uint32_t cur0 = reg[0];
                    uint32_t cur5 = reg[5];
                    if ((cur0 != 0xffffffffu || cur5 != 0xffffffffu) &&
                        (cur0 != s->want_regs[0] || (cur5 & 1u) != 1u)) {
                        for (int i = 0; i < 6; i++) reg[i] = s->want_regs[i];
                        DCAL_DSB();
                        s->rearm_cnt++;
                    }
                    sc3(91, m, 4096, 0);
                }
                sc3(6, fd, 0, 0);
            }
        }
        __sync_lock_release(&s->lock);
    }
exit_worker:
    __atomic_store_n(&s->worker_alive, 0u, __ATOMIC_RELEASE);
    return (void *)0;
}

/* Returns 1 when confirmed exited (or not running), 0 on timeout (preserves stop_worker & worker_started). */
static int stop_worker_sync(volatile struct dcal_state *s) {
    if (!__atomic_load_n(&s->worker_started, __ATOMIC_ACQUIRE)) return 1;
    __atomic_store_n(&s->stop_worker, 1u, __ATOMIC_RELEASE);
    for (int i = 0; i < 60; i++) {
        if (!__atomic_load_n(&s->worker_alive, __ATOMIC_ACQUIRE)) break;
        dcal_msleep(5u);
    }
    if (__atomic_load_n(&s->worker_alive, __ATOMIC_ACQUIRE)) {
        write_log("dcal_stop_to", s->active_preset, 0u, s->rearm_cnt);
        return 0;
    }
    dcal_msleep(5u);
    __atomic_store_n(&s->worker_started, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&s->stop_worker, 0u, __ATOMIC_RELEASE);
    return 1;
}

static int ensure_worker(volatile struct dcal_state *s) {
    if (__atomic_load_n(&s->worker_started, __ATOMIC_ACQUIRE)) {
        if (__atomic_load_n(&s->worker_alive, __ATOMIC_ACQUIRE)) {
            if (__atomic_load_n(&s->stop_worker, __ATOMIC_ACQUIRE)) {
                /* Prior stop_worker_sync timed out and worker is still exiting; refuse duplicate spawn. */
                write_log("dcal_wk_busy", s->active_preset, 0u, s->rearm_cnt);
                return 0;
            }
            return 1;
        }
        /* Prior timed-out worker has now exited; reclaim lifecycle state before respawning. */
        __atomic_store_n(&s->stop_worker, 0u, __ATOMIC_RELEASE);
        __atomic_store_n(&s->worker_started, 0u, __ATOMIC_RELEASE);
    }
#ifndef HOST_TEST
    uint32_t base = resolve_libobj_base(s);
    if (!base) return 0;
#endif
    if (__sync_lock_test_and_set(&s->worker_started, 1u)) return 0;
    __atomic_store_n(&s->stop_worker, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&s->worker_alive, 1u, __ATOMIC_RELEASE);
#ifdef HOST_TEST
    if (host_spawn_worker(dcal_keepalive_thread) == 0) {
        return 1;
    }
#else
    typedef int (*pt_create_fn)(uint32_t *, void *, void *(*)(void *), void *);
    typedef int (*pt_detach_fn)(uint32_t);
    /* Disassembly-verified ARM PLT offsets (bit 0 = 0), IDENTICAL on 2019 & 2021 libObj.so
     * (same proven PLTs used by FilmSimLUT.mod since V5.2.3; NEVER use 20+idx*12 due to Thumb veneers!):
     *   pthread_create = +0x00101260, pthread_detach = +0x000fecf4 */
    uint32_t tid = 0u;
    if (((pt_create_fn)(base + 0x00101260u))(&tid, (void *)0, dcal_keepalive_thread, (void *)0) == 0) {
        ((pt_detach_fn)(base + 0x000fecf4u))(tid);
        return 1;
    }
#endif
    __atomic_store_n(&s->worker_alive, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&s->worker_started, 0u, __ATOMIC_RELEASE);
    return 0;
}

static void dcal_off_cb(void) {
    volatile struct dcal_state *s = DC;
    s->cfg_preset = DCAL_OFF;
    s->active_preset = DCAL_OFF;
    stop_worker_sync(s);
    apply_vph_ccm(s, DCAL_OFF);
    save_persist(DCAL_OFF);
}

static void publish_dcal_cb(int active) {
    static const char cb_path[] = "/tmp_bt/mods/dcal_off.ptr";
    if (!active) {
        sc3(10 /* unlink */, (long)cb_path, 0, 0);
        return;
    }
    uint32_t rec[2];
    rec[0] = 0x4443414Cu; /* "DCAL" */
    rec[1] = (uint32_t)(uintptr_t)&dcal_off_cb;
    int fd = (int)sc3(5, (long)cb_path, 0x241, 0644);
    if (fd >= 0) {
        sc3(4, fd, (long)rec, 8);
        sc3(6, fd, 0, 0);
    }
}

__attribute__((section(".text.dcal_life"), used, visibility("default")))
void dcal_life(int on) {
    volatile struct dcal_state *s = DC;
    if (on == 0) {
        s->cfg_preset = DCAL_OFF;
        s->active_preset = DCAL_OFF;
        stop_worker_sync(s);
        apply_vph_ccm(s, DCAL_OFF);
        save_persist(DCAL_OFF);
        publish_dcal_cb(0);
        return;
    }
    if (on == 3) {
        uint8_t saved = DCAL_OFF;
        if (load_persist(&saved)) {
            s->cfg_preset = saved;
        } else {
            s->cfg_preset = DCAL_OFF;
        }
        if (s->cfg_preset >= DCAL_OFF) {
            s->active_preset = DCAL_OFF;
            publish_dcal_cb(0);
            write_log("dcal_boot_off", DCAL_OFF, 0u, 0u);
            return;
        }
    }
    if (s->cfg_preset >= DCAL_OFF) {
        s->active_preset = DCAL_OFF;
        stop_worker_sync(s);
        apply_vph_ccm(s, DCAL_OFF);
        publish_dcal_cb(0);
        if (on != 3) save_persist(DCAL_OFF);
        return;
    }
    int rc = apply_vph_ccm(s, s->cfg_preset);
    if (rc == 0) {
        if (on != 3) save_persist(s->cfg_preset);
        publish_dcal_cb(1);
        ensure_worker(s);
    } else if (on == 3) {
        /* Fail-safe: if VPH MMIO unavailable on boot, reset saved cfg so camera never loops */
        s->cfg_preset = DCAL_OFF;
        s->active_preset = DCAL_OFF;
        publish_dcal_cb(0);
        save_persist(DCAL_OFF);
    }
}
