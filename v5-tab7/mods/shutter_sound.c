/* ShutterSound: SMOD v2 native radio-popup mod for Tab 7 ("快門聲音").
 * - Opens Sony's native floating PAS_MenuListPopup (5 radio options):
 *     0: 日文 Charo     (a6400-charo-connect.pcm, 24,768 B -> Dslr_Emnt_WPS_Connect.bin, BEEP 0x33)
 *     1: 冰冰冰 Bling   (a6400-charo-shutter.pcm, 29,760 B -> Dslr_Emnt_WPS_PBC.bin,     BEEP 0x34)
 *     2: iPhone 快門    (a6400-charo-push.pcm,    18,560 B -> Dslr_Emnt_WPS_Push.bin,    BEEP 0x35)
 *     3: 靜音關閉       (mutes stock shutter beep; plays no custom sound)
 *     4: 原廠預設       (disables mod, unmounts bind mounts, restores 100% stock Sony beep)
 * - NOTE: Sony BEEP ID 0x32 is Dslr_Emnt_Wifi_Toggle_Off.bin (NOT WPS_Connect)! WPS slots are 0x33/0x34/0x35!
 * - Stages & MS_BIND mounts the 3 .pcm files ONCE on enable (NEVER re-truncates an active bind mount!).
 * - Hook 1: ObjSystemSound check @ libObj+0x297c30 (ref 0x05fafc30) to mute overlapping stock shutter beep.
 * - Hook 2: EventManager::push @ libObj+0x842598 (ref 0x0655a598) forwards event FIRST, then plays
 *   LkmBeepIF::beepPlay(0x33 + sound_idx) with re-entrancy guard and bounded log file.
 */
#include <stdint.h>
#include "lut_restore.h"

#define CFG_PATH    "/tmp_bt/mods/shutter_sound.cfg"
#define PERSIST_CFG "/tmp/a6400-ss.cfg"
#define LOG_PATH    "/tmp_bt/mods/shutter_sound.log"

#define CHARO_PCM_PATH  "/tmp_bt/mods/a6400-charo-connect.pcm"
#define BLING_PCM_PATH  "/tmp_bt/mods/a6400-charo-shutter.pcm"
#define IPHONE_PCM_PATH "/tmp_bt/mods/a6400-charo-push.pcm"

#define CHARO_PCM_SZ   24768u
#define BLING_PCM_SZ   29760u
#define IPHONE_PCM_SZ  18560u

#define WPS_CONNECT_DST "/usr/share/avsystemsound/Dslr_Emnt_WPS_Connect.bin"
#define WPS_PBC_DST     "/usr/share/avsystemsound/Dslr_Emnt_WPS_PBC.bin"
#define WPS_PUSH_DST    "/usr/share/avsystemsound/Dslr_Emnt_WPS_Push.bin"

/* Dedicated per-SD-slot APP/AA_RT targets & 1-based appBeepIds (all 5 Priority=2, vol=07/06, w2=01!).
 * CRITICAL: ALL 5 SD slots MUST share the exact same beeplist.txt Priority (2) as built-in 0x33/0x34/0x35!
 * Mixing Priority 4 (SelfTimer 0x2D/0x0E) before Priority 2 caused Sony RTOS priority arbiter to drop
 * slot 05 (Pri 2 < Pri 4) whenever slot 04 (Pri 4, e.g. 0.86s WAV) was still playing during menu cycling!
 * Bonus: leaving 0x2D/0x0E untouched keeps factory Self-Timer 2s/10s countdown beeps 100% stock.
 * Avoid 0x32 (Wifi_Toggle_Off, Backup vol=00). 2D char array guarantees zero R_ARM_ABS32 in PIE .mod! */
#define SD_MAX_SLOTS 5u
static const char SD_BIND_DSTS[SD_MAX_SLOTS][64] = {
    "/usr/share/avsystemsound/Dslr_Emnt_Wifi_Toggle.bin",       /* 0: 0x31 (Pri 2, vol=07/06) */
    "/usr/share/avsystemsound/Dslr_Emnt_T_On.bin",              /* 1: 0x29 (Pri 2, vol=07/06) */
    "/usr/share/avsystemsound/Dslr_Emnt_T_Off.bin",             /* 2: 0x2A (Pri 2, vol=07/06) */
    "/usr/share/avsystemsound/Dslr_Emnt_T_Back_Cancel.bin",     /* 3: 0x28 (Pri 2, vol=07/06) */
    "/usr/share/avsystemsound/Dslr_Emnt_Select_SwitchMode.bin", /* 4: 0x1D (Pri 2, vol=07/06) */
};
static const uint8_t SD_BEEP_IDS[SD_MAX_SLOTS] = { 0x31u, 0x29u, 0x2au, 0x28u, 0x1du };
static const char *sd_bind_dst(uint8_t k) {
    return (k < SD_MAX_SLOTS) ? SD_BIND_DSTS[k] : (const char *)0;
}

#define KEY_SHUTTER_FULL 0x15010032u
#define PHY_KEY_SHUTTER  0xa7
#define HOLD_DELAY_MS    180u
#define REPEAT_MS        95u

#ifdef TARGET_A6100
#ifdef LIBOBJ_2021
#define FN_BEEP_PLAY      (0x05c1f000u + 0x3f2c35u) /* A6100 libObj(2021) LkmBeepIF::beepPlay helper (Thumb) */
#define FN_INFRA_INST     (0x05c1f000u + 0x860315u) /* A6100 libObj(2021) InfraInput::GetInstance (Thumb) */
#define FN_INFRA_PHYKEY   (0x05c1f000u + 0x860fa9u) /* A6100 libObj(2021) InfraInput::GetPhyKeyStatusCache (Thumb) */
#else
#define FN_BEEP_PLAY      (0x05c1f000u + 0x3f2cadu) /* A6100 libObj(2019) LkmBeepIF::beepPlay helper (Thumb) */
#define FN_INFRA_INST     (0x05c1f000u + 0x860385u) /* A6100 libObj(2019) InfraInput::GetInstance (Thumb) */
#define FN_INFRA_PHYKEY   (0x05c1f000u + 0x861019u) /* A6100 libObj(2019) InfraInput::GetPhyKeyStatusCache (Thumb) */
#endif
#define FN_PTHREAD_CREATE (0x05c1f000u + 0x00101260u) /* A6100 libObj pthread_create@plt (ARM) */
#define FN_PTHREAD_DETACH (0x05c1f000u + 0x000fecf4u) /* A6100 libObj pthread_detach@plt (ARM) */
#else
#ifdef LIBOBJ_2021
#define FN_BEEP_PLAY     (0x05d18000u + 0x3f2c35u) /* libObj(2021) LkmBeepIF::beepPlay helper (Thumb) */
#define FN_INFRA_INST    (0x05d18000u + 0x860315u) /* libObj(2021) InfraInput::GetInstance (Thumb) */
#define FN_INFRA_PHYKEY  (0x05d18000u + 0x860fa9u) /* libObj(2021) InfraInput::GetPhyKeyStatusCache (Thumb) */
#else
#define FN_BEEP_PLAY     (0x05d18000u + 0x3f2cadu) /* libObj(2019) LkmBeepIF::beepPlay helper (Thumb) */
#define FN_INFRA_INST    (0x05d18000u + 0x860385u) /* libObj(2019) InfraInput::GetInstance (Thumb) */
#define FN_INFRA_PHYKEY  (0x05d18000u + 0x861019u) /* libObj(2019) InfraInput::GetPhyKeyStatusCache (Thumb) */
#endif
#define FN_PTHREAD_CREATE (0x05d18000u + 0x00101260u) /* libObj(2019/2021) pthread_create@plt (ARM) */
#define FN_PTHREAD_DETACH (0x05d18000u + 0x000fecf4u) /* libObj(2019/2021) pthread_detach@plt (ARM) */
#define FN_GET_DRIVE_MODE (0x155e6000u + 0x003fdc55u) /* viewUnified2(2019/2021) CmnViewModelWrpStlRecDriveMode::getDriveModeValue(int*) (Thumb) */
#endif

/* __smod_bss layout (--bss 32):
 *   [0] src_mode   (mlv2 sub_vals[0]: 0=內建, 1=SD卡, 2=靜音關閉, 3=原廠預設)
 *   [1] snd_idx    (mlv2 sub_vals[1]: 0..2 built-in OR 0..5 SD /tmp_bt/mods/sd_snd_<k>.pcm)
 *   [2] active_on  (1 while custom sound or silent is active; 0 in Stock passthrough — hooks stay alive!)
 *   [3] in_hook    (re-entrancy guard for ss_event_hook)
 *   [4] bound_mask    (bits 0..2: Connect/PBC/Push currently bind-mounted)
 *   [5] sd_bound_mask (bits 0..5: SD slots 0..5 currently bind-mounted to SD_BIND_DSTS[k])
 *   [6] sd_count      (number of available /tmp_bt/mods/sd_snd_0..5.pcm files, 0..6)
 *   [7] drive_mode    (0=Single, 1=Cont-Lo, 2=Cont-Mid, 3=Cont-Hi, 4=Cont-Hi+, 5+=Timer/Brk)
 */
struct ss_state {
    uint8_t  src_mode;
    uint8_t  snd_idx;
    uint8_t  active_on;
    uint8_t  in_hook;
    uint8_t  bound_mask;
    uint8_t  sd_bound_mask;
    uint8_t  sd_count;
    uint8_t  drive_mode; /* [7] 0=Single, 1=Cont-Lo, 2=Cont-Mid, 3=Cont-Hi, 4=Cont-Hi+, 5+=Timer/Brk */
    volatile uint32_t ev_press_seq;
    volatile uint32_t ev_press_ms;
    volatile uint32_t ev_fallback_ms;
    volatile uint32_t worker_started;
    volatile uint32_t worker_alive;
    volatile uint32_t stop_worker;
};
_Static_assert(sizeof(struct ss_state) == 32u, "ss_state size exceeds --bss 32");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden"), aligned(4)));
#define SS     ((volatile struct ss_state *)__builtin_assume_aligned((void *)__smod_bss, 4))
#define ss_cfg ((volatile uint8_t *)__smod_bss)

#ifndef SS_EXTERNAL_PCM
extern const uint8_t ss_charo_pcm[]  __attribute__((visibility("hidden")));
extern const uint8_t ss_bling_pcm[]  __attribute__((visibility("hidden")));
extern const uint8_t ss_iphone_pcm[] __attribute__((visibility("hidden")));
#endif

extern int ss_original_sound_check(void *sys_sound_data, uint32_t sound_id)
    __attribute__((visibility("hidden")));
extern uint32_t ss_original_event_push(void *mgr, void *ev, uint32_t notify)
    __attribute__((visibility("hidden")));

typedef void (*beep_play_fn)(int);
typedef void (*get_drive_mode_fn)(int *);

#ifndef TARGET_A6100
/* Query Sony's live Drive Mode on the Event thread with 8-byte fail-closed prologue check.
 * Returns: 0=Single, 1=Cont-Lo, 2=Cont-Mid, 3=Cont-Hi, 4=Cont-Hi+, 5/6=Timer/Single-Bracket. */
static uint8_t query_drive_mode_safe(void) {
    volatile uint32_t fn = FN_GET_DRIVE_MODE;
    const volatile uint32_t *w = (const volatile uint32_t *)(uintptr_t)(fn & ~1u);
    if (w[0] != 0x41f0e92du || w[1] != 0xaf00b08au) return 0u;
    int dm = 0;
    ((get_drive_mode_fn)(uintptr_t)fn)(&dm);
    return (dm >= 0 && dm <= 6) ? (uint8_t)dm : 0u;
}
#else
static uint8_t query_drive_mode_safe(void) { return 4u; }
#endif

#ifdef HOST_TEST
long host_sc3(long n, long a, long b, long c);
long host_sc5(long n, long a, long b, long c, long d, long e);
static long sc3(long n, long a, long b, long c) { return host_sc3(n, a, b, c); }
static long sc5(long n, long a, long b, long c, long d, long e) { return host_sc5(n, a, b, c, d, e); }
#else
static long sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static long sc5(long n, long a, long b, long c, long d, long e) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c,
                  r3 __asm__("r3") = d, r4 __asm__("r4") = e;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r7) : "memory");
    return r0;
}
#endif

static void write_file_bytes(const char *path, const void *buf, uint32_t sz) {
    int fd = (int)sc3(5, (long)path, 0x241 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
    if (fd >= 0) {
        uint32_t off = 0;
        while (off < sz) {
            long w = sc3(4, fd, (long)((const uint8_t *)buf + off), (long)(sz - off));
            if (w <= 0) break;
            off += (uint32_t)w;
        }
        sc3(6, fd, 0, 0);
    }
}

static int str_contains(const char *hay, int hlen, const char *needle) {
    int nlen = 0;
    while (needle[nlen]) nlen++;
    if (!nlen || hlen < nlen) return 0;
    for (int i = 0; i <= hlen - nlen; i++) {
        int ok = 1;
        for (int j = 0; j < nlen; j++) {
            if (hay[i + j] != needle[j]) { ok = 0; break; }
        }
        if (ok) return 1;
    }
    return 0;
}

static int is_mounted_mask(void) {
    int mask = 0;
    int fd = (int)sc3(5, (long)"/proc/mounts", 0, 0);
    if (fd < 0) return 0;
    char chunk[256];
    char line[256];
    int llen = 0;
    for (;;) {
        long r = sc3(3, fd, (long)chunk, (long)sizeof(chunk));
        if (r <= 0) break;
        for (long i = 0; i < r; i++) {
            char ch = chunk[i];
            if (ch == '\n' || llen >= (int)sizeof(line) - 1) {
                line[llen] = 0;
                if (str_contains(line, llen, WPS_CONNECT_DST)) mask |= 1;
                if (str_contains(line, llen, WPS_PBC_DST))     mask |= 2;
                if (str_contains(line, llen, WPS_PUSH_DST))    mask |= 4;
                llen = 0;
            } else {
                line[llen++] = ch;
            }
        }
    }
    if (llen > 0) {
        line[llen] = 0;
        if (str_contains(line, llen, WPS_CONNECT_DST)) mask |= 1;
        if (str_contains(line, llen, WPS_PBC_DST))     mask |= 2;
        if (str_contains(line, llen, WPS_PUSH_DST))    mask |= 4;
    }
    sc3(6, fd, 0, 0);
    return mask;
}

static int stage_and_bind_slot(const char *src, const uint8_t *pcm, uint32_t sz,
                               const char *dst, int already_mounted) {
    /* CRITICAL: If already MS_BIND mounted, NEVER O_TRUNC the backing file in place! */
    if (already_mounted) return 1;
#ifdef SS_EXTERNAL_PCM
    (void)pcm; (void)sz;
    int fd = (int)sc3(5, (long)src, 0, 0);
    if (fd < 0) return 0;
    sc3(6, fd, 0, 0);
#else
    write_file_bytes(src, pcm, sz);
#endif
    long rc = sc5(21 /* __NR_mount */, (long)src, (long)dst, 0, 4096 /* MS_BIND */, 0);
    return (rc == 0) ? 1 : 0;
}

static int file_exists_ro(const char *path) {
    int fd = (int)sc3(5, (long)path, 0, 0);
    if (fd < 0) return 0;
    sc3(6, fd, 0, 0);
    return 1;
}

static uint8_t count_sd_pcm_files(void) {
    char p[32] = "/tmp_bt/mods/sd_snd_0.pcm";
    uint8_t cnt = 0u;
    for (uint8_t i = 0u; i < SD_MAX_SLOTS; i++) {
        p[20] = (char)('0' + i);
        if (!file_exists_ro(p)) break;
        cnt++;
    }
    return cnt;
}

static int bind_sd_slot(uint8_t k) {
    if (k >= SD_MAX_SLOTS) return 0;
    if (SS->sd_bound_mask & (uint8_t)(1u << k)) return 1;
    char p[32] = "/tmp_bt/mods/sd_snd_0.pcm";
    p[20] = (char)('0' + k);
    if (!file_exists_ro(p)) return 0;
    const char *dst = sd_bind_dst(k);
    if (!dst) return 0;
    sc3(52 /* __NR_umount2 */, (long)dst, 2 /* MNT_DETACH */, 0);
    long rc = sc5(21 /* __NR_mount */, (long)p, (long)dst, 0, 4096 /* MS_BIND */, 0);
    if (rc == 0) {
        SS->sd_bound_mask |= (uint8_t)(1u << k);
        return 1;
    }
    return 0;
}

static int ensure_active_mounts(uint8_t src_mode, uint8_t snd_idx) {
    int mask = is_mounted_mask();
    int ok = 0;
    if (src_mode == 0u) {
#ifdef SS_EXTERNAL_PCM
        ok += stage_and_bind_slot(CHARO_PCM_PATH,  0, 0, WPS_CONNECT_DST, (mask & 1) != 0);
        ok += stage_and_bind_slot(BLING_PCM_PATH,  0, 0, WPS_PBC_DST,     (mask & 2) != 0);
        ok += stage_and_bind_slot(IPHONE_PCM_PATH, 0, 0, WPS_PUSH_DST,    (mask & 4) != 0);
#else
        ok += stage_and_bind_slot(CHARO_PCM_PATH,  ss_charo_pcm,  CHARO_PCM_SZ,  WPS_CONNECT_DST, (mask & 1) != 0);
        ok += stage_and_bind_slot(BLING_PCM_PATH,  ss_bling_pcm,  BLING_PCM_SZ,  WPS_PBC_DST,     (mask & 2) != 0);
        ok += stage_and_bind_slot(IPHONE_PCM_PATH, ss_iphone_pcm, IPHONE_PCM_SZ, WPS_PUSH_DST,    (mask & 4) != 0);
#endif
    } else if (src_mode == 1u) {
        uint8_t n = count_sd_pcm_files();
        SS->sd_count = n;
        if (n > 0u) {
            uint8_t k = (snd_idx < n) ? snd_idx : 0u;
            ok += bind_sd_slot(k);
        }
    }
    SS->bound_mask = (uint8_t)is_mounted_mask();
    return ok;
}

static void unbind_v43_sounds(void) {
    sc3(52 /* __NR_umount2 */, (long)WPS_CONNECT_DST, 2 /* MNT_DETACH */, 0);
    sc3(52 /* __NR_umount2 */, (long)WPS_PBC_DST,     2 /* MNT_DETACH */, 0);
    sc3(52 /* __NR_umount2 */, (long)WPS_PUSH_DST,    2 /* MNT_DETACH */, 0);
    for (uint8_t k = 0u; k < SD_MAX_SLOTS; k++) {
        if (SS->sd_bound_mask & (uint8_t)(1u << k)) {
            const char *dst = sd_bind_dst(k);
            if (dst) sc3(52 /* __NR_umount2 */, (long)dst, 2 /* MNT_DETACH */, 0);
        }
    }
    SS->bound_mask = 0u;
    SS->sd_bound_mask = 0u;
}

static int active_beep_id(void) {
    uint8_t src = SS->src_mode;
    if (src == 0u) {
        uint8_t k = SS->snd_idx;
        return (k < 3u) ? (0x33 + (int)k) : 0x33;
    }
    if (src == 1u && SS->sd_count > 0u) {
        uint8_t k = (SS->snd_idx < SS->sd_count) ? SS->snd_idx : 0u;
        if (k < SD_MAX_SLOTS && (SS->sd_bound_mask & (uint8_t)(1u << k))) {
            return (int)SD_BEEP_IDS[k];
        }
    }
    return -1;
}

static void copy_sound_name(uint8_t idx, uint8_t *dst) {
    static const char SOUND_FILES[5][32] = {
        "a6400-charo-connect.pcm",
        "a6400-charo-shutter.pcm",
        "a6400-charo-push.pcm",
        "SILENT",
        "STOCK",
    };
    const char *fn = SOUND_FILES[(idx < 5u) ? idx : 0u];
    int n = 0;
    for (int i = 0; fn[i] && n < 47; i++) dst[n++] = (uint8_t)fn[i];
}

static void write_cfg(int enabled, int bound) {
    uint8_t buf[64];
    for (int i = 0; i < (int)sizeof(buf); i++) buf[i] = 0;
    buf[0] = 'S'; buf[1] = 'H'; buf[2] = 'S'; buf[3] = 'D';
    buf[4] = (uint8_t)(enabled ? 1u : 0u);
    buf[5] = ss_cfg[0];
    buf[6] = 0u;
    buf[7] = 0u;
    buf[8] = 3u;
    buf[9] = (uint8_t)bound;
    copy_sound_name(ss_cfg[0], buf + 16);
    write_file_bytes(CFG_PATH, buf, sizeof(buf));
}

static void log_state(const char *tag, int on, uint8_t s_idx, int bound, int beep_id) {
    char b[80];
    int n = 0;
    while (tag[n] && n < 24) { b[n] = tag[n]; n++; }
    const char *m1 = " on=";
    for (int i = 0; m1[i]; i++) b[n++] = m1[i];
    b[n++] = (char)('0' + (on ? 1 : 0));
    const char *m2 = " s=";
    for (int i = 0; m2[i]; i++) b[n++] = m2[i];
    b[n++] = (char)('0' + (s_idx % 10));
    const char *m3 = " v43=3 bind=";
    for (int i = 0; m3[i]; i++) b[n++] = m3[i];
    b[n++] = (char)('0' + (bound % 10));
    if (beep_id >= 0) {
        static const char HEX[] = "0123456789abcdef";
        const char *m4 = " beep=0x";
        for (int i = 0; m4[i]; i++) b[n++] = m4[i];
        b[n++] = HEX[(beep_id >> 4) & 0xf];
        b[n++] = HEX[beep_id & 0xf];
    }
    b[n++] = '\n';
    /* O_TRUNC keeps log tiny (<100 B) even during 11 fps continuous burst shooting */
    write_file_bytes(LOG_PATH, b, (uint32_t)n);
}

__attribute__((section(".text.ss_sound_hook"), used))
int ss_sound_hook(void *sys_sound_data, uint32_t sound_id) {
    if (SS->active_on) {
        /* Mute stock shutter beep (1/2/3) while ShutterSound is active (built-in, SD, or silent). */
        if (sound_id == 1u || sound_id == 2u || sound_id == 3u) {
            return 6;
        }
    }
    return ss_original_sound_check(sys_sound_data, sound_id);
}

static void maybe_restore_lut_on_poweroff(void) {
    /* Cover shutdown before FilmSimLUT publishes its first restore callback. */
    int marker = (int)sc3(5, (long)LUT_SHUTDOWN_PATH, 0x41 /* O_WRONLY|O_CREAT */, 0644);
    if (marker >= 0) sc3(6, marker, 0, 0);
    int fd = (int)sc3(5, (long)LUT_RESTORE_PATH, 0, 0);
    if (fd < 0) return;
    uint32_t rec[3];
    long r = sc3(3, fd, (long)rec, sizeof(rec));
    sc3(6, fd, 0, 0);
    if ((r != 8 && r != (long)sizeof(rec)) || rec[0] != LUT_RESTORE_MAGIC || (rec[1] & 1u) == 0u) return;
    if (r == 8) {
#ifdef HOST_TEST
        extern void host_invoke_legacy_poff_cb(uint32_t fn);
        host_invoke_legacy_poff_cb(rec[1]);
#else
        ((void (*)(void))(uintptr_t)rec[1])();
#endif
        return;
    }
    for (int attempt = 0; attempt < 2; attempt++) {
#ifdef HOST_TEST
        extern int host_invoke_poff_cb(uint32_t fn);
        int rc = host_invoke_poff_cb(rec[1]);
#else
        int rc = ((int (*)(void))(uintptr_t)rec[1])();
#endif
        /* An exhausted lock wait already consumed the shutdown retry window. */
        if (rc != 0) break;
    }
}

/* Verified Sony ILCE-6400 physical button event IDs (from viewUnified2.so getConfigInputTable) */
#define KEY_MENU_PRESS    0x15010102u
#define KEY_MENU_RELEASE  0x15010101u
#define KEY_C1_PRESS      0x15010322u
#define KEY_C1_RELEASE    0x15010321u
#define KEY_C1B_PRESS     0x150102b2u
#define KEY_C1B_RELEASE   0x150102b1u
#define KEY_C1C_PRESS     0x15010492u
#define KEY_C1C_RELEASE   0x15010491u
#define KEY_C2DEL_PRESS   0x150100f2u
#define KEY_C2DEL_RELEASE 0x150100f1u
#define KEY_C2B_PRESS     0x15010332u
#define KEY_C2B_RELEASE   0x15010331u
#define KEY_AEL_PRESS     0x15010132u
#define KEY_AEL_RELEASE   0x15010131u

__attribute__((section(".data"), used)) static volatile uint32_t ss_hk_down_ms    = 0u;
__attribute__((section(".data"), used)) static volatile uint32_t ss_hk_down_group = 0u;
__attribute__((section(".data"), used)) static volatile uint8_t  ss_summon_lock   = 0u;

static uint32_t ss_now_ms(void) {
    struct { long tv_sec; long tv_nsec; } ts = { 0, 0 };
    sc3(263 /* __NR_clock_gettime */, 1 /* CLOCK_MONOTONIC */, (long)&ts, 0);
    uint32_t sub = (uint32_t)(((uint64_t)(uint32_t)ts.tv_nsec * 4295ULL) >> 32);
    if (sub >= 1000u) sub = 999u;
    uint32_t ms = (uint32_t)ts.tv_sec * 1000u + sub;
    return ms ? ms : 1u;
}

static void ss_msleep(uint32_t ms) {
    struct { long tv_sec; long tv_nsec; } ts;
    ts.tv_sec = 0;
    ts.tv_nsec = (long)ms * 1000000L;
    sc3(162 /* __NR_nanosleep */, (long)&ts, 0, 0);
}

static uint8_t read_lut_hotkey_mode(void) {
    /* Only called on a >=450ms hold release of MENU/C1/C2/AEL (zero hot-path I/O!). */
    static const char ram_p[] = "/tmp_bt/mods/lut_hotkey.cfg";
    static const char per_p[] = "/tmp/a6400-luthk.cfg";
    int fd = (int)sc3(5, (long)ram_p, 0, 0);
    if (fd < 0) fd = (int)sc3(5, (long)per_p, 0, 0);
    if (fd < 0) return 0u; /* Default: 0 = Long-Press MENU */
    uint8_t b[16];
    long r = sc3(3, fd, (long)b, 16);
    sc3(6, fd, 0, 0);
    if (r >= 7 && b[0] == 'L' && b[1] == 'T' && b[2] == 'H' && b[3] == 'K' &&
        b[4] == 1u && b[5] <= 4u && b[6] == (uint8_t)(b[5] ^ 0x5au)) {
        return b[5];
    }
    return 0u;
}

/* Group physical + logical twin event IDs emitted by a single button press/release
 * (e.g. A6400 C1 emits 0x150102b2 + 0x15010322 on press, and 0x150102b1 + 0x15010321 on release).
 * Returns: 1=MENU, 2=C1, 3=C2/Del, 4=AEL, 0=none. */
static uint32_t hk_group(uint32_t id) {
    uint32_t base = id & 0xfffffff0u;
    if (base == (KEY_MENU_PRESS & 0xfffffff0u)) return 1u;
    if (base == (KEY_C1_PRESS & 0xfffffff0u) ||
        base == (KEY_C1B_PRESS & 0xfffffff0u) ||
        base == (KEY_C1C_PRESS & 0xfffffff0u)) return 2u;
    if (base == (KEY_C2DEL_PRESS & 0xfffffff0u) ||
        base == (KEY_C2B_PRESS & 0xfffffff0u)) return 3u;
    if (base == (KEY_AEL_PRESS & 0xfffffff0u)) return 4u;
    return 0u;
}

static int is_hk_press(uint32_t id) {
    return ((id & 0xfu) == 2u) && (hk_group(id) != 0u);
}

static int is_hk_release(uint32_t id) {
    return ((id & 0xfu) == 1u) && (hk_group(id) != 0u);
}

static int hk_matches_mode(uint32_t group, uint8_t mode) {
    return mode < 4u && group == (uint32_t)mode + 1u;
}

static void maybe_summon_lut(void) {
    if (__sync_lock_test_and_set(&ss_summon_lock, 1u)) return;
    static const char cb_path[] = "/tmp_bt/mods/lut_summon.ptr";
    int fd = (int)sc3(5, (long)cb_path, 0, 0);
    if (fd >= 0) {
        uint32_t rec[2] = { 0u, 0u };
        long r = sc3(3, fd, (long)rec, 8);
        sc3(6, fd, 0, 0);
        if (r == 8 && rec[0] == 0x4c53554du /* "LSUM" */ && (rec[1] & 1u) != 0u) {
            ((void (*)(void))(uintptr_t)rec[1])();
        }
    }
    __sync_lock_release(&ss_summon_lock);
}

__attribute__((section(".text.ss_event_hook"), used))
uint32_t ss_event_hook(void *mgr, void *ev, uint32_t notify) {
    /* CRITICAL: Read event ID BEFORE forwarding to Sony's EventManager::push!
     * On real 4-core SMP PREEMPT-RT hardware, the consumer thread can pop and free `ev`
     * before ss_original_event_push() returns (reading ev+4 after push is a use-after-free!). */
    uint32_t id = ev ? *(const volatile uint32_t *)((uintptr_t)ev + 4u) : 0u;
    if (id == 0x15010012u /* KEY_POWER_OFF */) {
        maybe_restore_lut_on_poweroff();
    } else if (is_hk_press(id)) {
        uint32_t g = hk_group(id);
        uint32_t now = ss_now_ms();
        uint32_t t0 = __atomic_load_n(&ss_hk_down_ms, __ATOMIC_ACQUIRE);
        uint32_t g0 = __atomic_load_n(&ss_hk_down_group, __ATOMIC_ACQUIRE);
        /* Accept a fresh press if idle, stale (>5.5s), or a different hotkey group.
         * Twin press events from the same physical button share the same group and keep t0. */
        if (t0 == 0u || (now - t0) > 5500u || g0 != g) {
            __atomic_store_n(&ss_hk_down_group, g, __ATOMIC_RELEASE);
            __atomic_store_n(&ss_hk_down_ms, now, __ATOMIC_RELEASE);
        }
    } else if (!is_hk_release(id) && (id & 0xffff000fu) == 0x15010002u) {
        /* Cancel pending long-press only when a DIFFERENT non-hotkey physical button is PRESSED;
         * ignore trailing key-release (0x...1), repeat (0x...4), and status events. */
        if (__atomic_load_n(&ss_hk_down_ms, __ATOMIC_ACQUIRE) != 0u) {
            __atomic_store_n(&ss_hk_down_ms, 0u, __ATOMIC_RELEASE);
        }
    }
    uint32_t ret = ss_original_event_push(mgr, ev, notify);
    if (is_hk_release(id)) {
        uint32_t g = hk_group(id);
        uint32_t g0 = __atomic_load_n(&ss_hk_down_group, __ATOMIC_ACQUIRE);
        if (g0 == g) {
            uint32_t t0 = __atomic_exchange_n(&ss_hk_down_ms, 0u, __ATOMIC_SEQ_CST);
            if (t0 != 0u) {
                uint32_t dt = ss_now_ms() - t0;
                uint32_t min_ms = (g == 1u) ? 550u : (g == 2u) ? 200u : 300u;
                if (dt >= min_ms && dt <= 5000u) {
                    uint8_t mode = read_lut_hotkey_mode();
                    if (hk_matches_mode(g, mode)) {
                        maybe_summon_lut();
                    }
                }
            }
        }
    } else if (id == KEY_SHUTTER_FULL && SS->active_on) {
        int bid = active_beep_id();
        if (bid >= 0 && !__sync_lock_test_and_set(&SS->in_hook, 1u)) {
            uint8_t dm = query_drive_mode_safe();
            __atomic_store_n(&SS->drive_mode, dm, __ATOMIC_RELEASE);
            uint32_t now = ss_now_ms();
            __atomic_store_n(&SS->ev_press_ms, now, __ATOMIC_RELAXED);
            __atomic_add_fetch(&SS->ev_press_seq, 1u, __ATOMIC_RELEASE);
            uint32_t fb_ms = __atomic_load_n(&SS->ev_fallback_ms, __ATOMIC_ACQUIRE);
            if (!fb_ms || (uint32_t)(now - fb_ms) >= 40u) {
                ((beep_play_fn)FN_BEEP_PLAY)(bid);
            }
            __sync_lock_release(&SS->in_hook);
        }
    }
    return ret;
}

static void *ss_burst_worker(void *arg) {
    (void)arg;
    typedef void *(*infra_inst_fn)(void);
    typedef int (*infra_phy_fn)(void *, int, void *);
    volatile struct ss_state *s = SS;
    __atomic_store_n(&s->worker_alive, 1u, __ATOMIC_RELEASE);

    void *keys = (void *)0;
    uint32_t last_seq = __atomic_load_n(&s->ev_press_seq, __ATOMIC_ACQUIRE);
    uint32_t hold_ms = 0u;
    uint8_t armed = 0u;
    uint8_t repeating = 0u;
    uint8_t unseen_ev_ticks = 0u;

    for (;;) {
        ss_msleep(10u);
        if (__atomic_load_n(&s->stop_worker, __ATOMIC_ACQUIRE)) break;

        int bid = s->active_on ? active_beep_id() : -1;
        if (bid < 0) {
            armed = 0u;
            repeating = 0u;
            unseen_ev_ticks = 0u;
            last_seq = __atomic_load_n(&s->ev_press_seq, __ATOMIC_ACQUIRE);
            continue;
        }

        if (!keys) {
            keys = ((infra_inst_fn)FN_INFRA_INST)();
            if (!keys) continue;
        }

        uint32_t now = ss_now_ms();
        uint32_t cur_seq = __atomic_load_n(&s->ev_press_seq, __ATOMIC_ACQUIRE);
        if (cur_seq != last_seq) {
            /* Initial tap was handled immediately by ss_event_hook; arm burst hold from ev_press_ms. */
            last_seq = cur_seq;
            hold_ms = __atomic_load_n(&s->ev_press_ms, __ATOMIC_RELAXED);
            if (!hold_ms) hold_ms = now;
            armed = 1u;
            repeating = 0u;
            unseen_ev_ticks = 0u;
            continue;
        }

        int phy = ((infra_phy_fn)FN_INFRA_PHYKEY)(keys, PHY_KEY_SHUTTER, (void *)0);
        if (phy != 1) {
            armed = 0u;
            repeating = 0u;
            unseen_ev_ticks = 0u;
            continue;
        }

        /* Drive-Mode gate: ONLY auto-repeat burst sounds in Continuous Shooting (1=Lo, 2=Mid, 3=Hi, 4=Hi+).
         * In Single Shooting (0) or Self-Timer / Single Bracket (5/6), never repeat while held! */
        uint8_t dm = __atomic_load_n(&s->drive_mode, __ATOMIC_ACQUIRE);
        if (dm < 1u || dm > 4u) {
            armed = 0u;
            repeating = 0u;
            unseen_ev_ticks = 0u;
            continue;
        }

        if (!armed) {
            /* Fallback trigger in case EventManager skipped KEY_SHUTTER_FULL during ultra-fast taps. */
            if (unseen_ev_ticks < 2u) {
                unseen_ev_ticks++;
                continue;
            }
            unseen_ev_ticks = 0u;
            armed = 1u;
            repeating = 0u;
            hold_ms = now;
            __atomic_store_n(&s->ev_fallback_ms, now, __ATOMIC_RELEASE);
            ((beep_play_fn)FN_BEEP_PLAY)(bid);
            continue;
        }

        uint32_t init_ms = (dm == 1u) ? 280u : (dm == 2u) ? 200u : HOLD_DELAY_MS;
        uint32_t rep_ms  = (dm == 1u) ? 330u : (dm == 2u) ? 165u : (dm == 3u) ? 125u : REPEAT_MS;
        uint32_t wait_ms = repeating ? rep_ms : init_ms;
        uint32_t elapsed = (uint32_t)(now - hold_ms);
        if (elapsed >= wait_ms) {
            cur_seq = __atomic_load_n(&s->ev_press_seq, __ATOMIC_ACQUIRE);
            int cur_bid = s->active_on ? active_beep_id() : -1;
            uint8_t cur_dm = __atomic_load_n(&s->drive_mode, __ATOMIC_ACQUIRE);
            if (cur_seq == last_seq && !__atomic_load_n(&s->stop_worker, __ATOMIC_ACQUIRE) &&
                cur_bid >= 0 && cur_dm >= 1u && cur_dm <= 4u) {
                ((beep_play_fn)FN_BEEP_PLAY)(cur_bid);
                repeating = 1u;
                hold_ms = (elapsed < wait_ms * 2u) ? (hold_ms + wait_ms) : now;
            }
        }
    }

    __atomic_store_n(&s->worker_alive, 0u, __ATOMIC_RELEASE);
    return (void *)0;
}

static int stop_worker_sync(void) {
    volatile struct ss_state *s = SS;
    if (!__atomic_load_n(&s->worker_started, __ATOMIC_ACQUIRE)) return 1;
    __atomic_store_n(&s->stop_worker, 1u, __ATOMIC_RELEASE);
    for (int i = 0; i < 60; i++) {
        if (!__atomic_load_n(&s->worker_alive, __ATOMIC_ACQUIRE)) break;
        ss_msleep(5u);
    }
    if (__atomic_load_n(&s->worker_alive, __ATOMIC_ACQUIRE)) {
        /* Preserve stop_worker=1 & worker_started=1 until the worker actually exits. */
        return 0;
    }
    ss_msleep(5u);
    __atomic_store_n(&s->worker_started, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&s->stop_worker, 0u, __ATOMIC_RELEASE);
    return 1;
}

static int ensure_worker(void) {
    volatile struct ss_state *s = SS;
    if (__atomic_load_n(&s->worker_started, __ATOMIC_ACQUIRE)) {
        if (__atomic_load_n(&s->worker_alive, __ATOMIC_ACQUIRE)) {
            return __atomic_load_n(&s->stop_worker, __ATOMIC_ACQUIRE) ? 0 : 1;
        }
        __atomic_store_n(&s->stop_worker, 0u, __ATOMIC_RELEASE);
        __atomic_store_n(&s->worker_started, 0u, __ATOMIC_RELEASE);
    }
    if (__sync_lock_test_and_set(&s->worker_started, 1u)) return 0;
    __atomic_store_n(&s->stop_worker, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&s->worker_alive, 1u, __ATOMIC_RELEASE);
    typedef int (*pt_create_fn)(uint32_t *, void *, void *(*)(void *), void *);
    typedef int (*pt_detach_fn)(uint32_t);
    uint32_t tid = 0u;
    if (((pt_create_fn)FN_PTHREAD_CREATE)(&tid, (void *)0, ss_burst_worker, (void *)0) == 0) {
        ((pt_detach_fn)FN_PTHREAD_DETACH)(tid);
        return 1;
    }
    __atomic_store_n(&s->worker_alive, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&s->worker_started, 0u, __ATOMIC_RELEASE);
    return 0;
}

static void save_persist_sound(uint8_t src_mode, uint8_t snd_idx) {
    if (src_mode > 3u) src_mode = 0u;
    if (snd_idx >= SD_MAX_SLOTS) snd_idx = 0u;
    uint8_t b[16];
    for (int i = 0; i < 16; i++) b[i] = 0u;
    b[0] = 'S'; b[1] = 'S'; b[2] = 'C'; b[3] = 'F';
    b[4] = 2u;
    b[5] = src_mode;
    b[6] = snd_idx;
    b[7] = (uint8_t)(src_mode ^ snd_idx ^ 0x5au);
    write_file_bytes(PERSIST_CFG, b, sizeof(b));
}

static int load_persist_sound(uint8_t *out_src, uint8_t *out_idx) {
    int fd = (int)sc3(5, (long)PERSIST_CFG, 0, 0);
    if (fd < 0) return 0;
    uint8_t b[16];
    long r = sc3(3, fd, (long)b, (long)sizeof(b));
    sc3(6, fd, 0, 0);
    if (r < 8 || b[0] != 'S' || b[1] != 'S' || b[2] != 'C' || b[3] != 'F') return 0;
    if (b[4] == 2u && b[5] <= 3u && b[6] < SD_MAX_SLOTS && b[7] == (uint8_t)(b[5] ^ b[6] ^ 0x5au)) {
        *out_src = b[5];
        *out_idx = b[6];
        return 1;
    }
    /* Backward compatibility with v1 SSCF */
    if (b[4] == 1u && b[5] <= 4u && b[6] == (uint8_t)(b[5] ^ 0x5au)) {
        if (b[5] < 3u) { *out_src = 0u; *out_idx = b[5]; }
        else if (b[5] == 3u) { *out_src = 2u; *out_idx = 0u; }
        else { *out_src = 3u; *out_idx = 0u; }
        return 1;
    }
    return 0;
}

__attribute__((section(".text.ss_life"), used))
void ss_life(int on) {
    if (on == 0) {
        SS->active_on = 0u;
        __sync_synchronize();
        stop_worker_sync();
        unbind_v43_sounds();
        save_persist_sound(3u, 0u);
        write_cfg(0, 0);
        log_state("shutter_sound", 0, 3u, 0, -1);
        return;
    }
    if (on == 3) {
        /* Boot auto-on: restore user's saved source + sound choice across reboots. */
        uint8_t saved_src = 0u, saved_idx = 0u;
        if (load_persist_sound(&saved_src, &saved_idx)) {
            SS->src_mode = saved_src;
            SS->snd_idx  = saved_idx;
        }
    }
    uint8_t src = SS->src_mode;
    uint8_t idx = SS->snd_idx;
    if (src >= 3u) {
        /* Stock passthrough: unmute stock beep & unbind mounts, keep hooks alive! */
        SS->active_on = 0u;
        __sync_synchronize();
        stop_worker_sync();
        unbind_v43_sounds();
        if (on == 1 || on == 2) save_persist_sound(3u, 0u);
        write_cfg(0, 0);
        log_state("shutter_sound", 0, 3u, 0, -1);
        return;
    }
    int bound = ensure_active_mounts(src, idx);
    SS->active_on = 1u;
    __sync_synchronize();
    int bid = active_beep_id();
    if (bid >= 0) {
        ensure_worker();
    } else {
        stop_worker_sync();
    }
    if (on == 1 || on == 2) save_persist_sound(src, idx);
    write_cfg(1, bound);
    int preview = -1;
    if (on == 2 && bid >= 0) {
        preview = bid;
        ((beep_play_fn)FN_BEEP_PLAY)(preview);
    }
    uint8_t log_s = (src == 1u) ? (uint8_t)(4u + idx) : (uint8_t)((src << 2) | (idx & 3u));
    log_state("shutter_sound", 1, log_s, bound, preview);
}
