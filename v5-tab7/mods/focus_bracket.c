/* FocusBracket: SMOD v2 Focus Bracketing for Sony ILCE-6400 FW 2.00 (2019 & 2021 Universal).
 *
 * - Adds a Tab 7 ("Mods") nested submenu ("對焦包圍" / "对焦包围" / "Focus Bracket") with:
 *     模式 (風光 5 張 / 微距 40 張 / 自訂), 步進寬度 (1..10), 拍攝張數 (5..100),
 *     對焦順序 (0->+ 遠 / 0->- ->+), 拍攝間隔 (最短 / 1..10 秒).
 * - Uses verified A6400 FW 2.00 libObj.so PLT & internal symbols:
 *     ObjCamera::MSGID_SYNC_STEP_FOCUS_CMD (0x3100, 0x6530, PARAMID_STEP_FOCUS_DIR 0x9c40)
 *     + EventManager::push S2 (0x15010032 / 0x15010031)
 *     + WriteStillComp save-sync hook (2019 +0x8a751c / 2021 +0x8a74ac, 12B identical prologue).
 * - Auto-disables Tab 7 toggle via core_qemu.c "DOFF" handshake (__smod_bss+16) when done.
 * - Recommended camera state: MF or AF-S, Single Shooting, Long Exposure NR = OFF.
 * - Writes diagnostic log to /tmp_bt/mods/focus_bracket.log.
 */
#include <stdint.h>

__attribute__((visibility("hidden"))) extern uint8_t __smod_bss[];
#define g_libobj_base (((volatile uint32_t *)(__smod_bss + 8))[0])
#define g_self_off    (((volatile uint32_t *)(__smod_bss + 16))[0])
#define DOFF_MAGIC    0x444f4646u

/* GOT-verified A6400 FW 2.00 libObj.so ARM PLT stubs (100% identical in 2019 & 2021) */
#define LIBOBJ_ADDR(off)    (g_libobj_base + (off))
#define FN_OBJMSG_CTOR      ((void (*)(void *, uint32_t, uint32_t))LIBOBJ_ADDR(0x000fff98u))
#define FN_OBJMSG_CTOR0     ((void (*)(void *))LIBOBJ_ADDR(0x000fff30u))
#define FN_OBJMSG_DTOR      ((void (*)(void *))LIBOBJ_ADDR(0x000ff798u))
#define FN_OBJMSG_ADDPARAM  ((void (*)(void *, uint32_t, const void *))LIBOBJ_ADDR(0x00101d60u))
#define FN_PARAM_INT_CTOR   ((void (*)(void *, int32_t))LIBOBJ_ADDR(0x00100ae8u))
#define FN_PARAM_INT_DTOR   ((void (*)(void *))LIBOBJ_ADDR(0x000ff114u))
#define FN_ISSUE_CMD_SYNC   ((int (*)(void *, void *, void *))LIBOBJ_ADDR(0x001006d0u))
#define FN_PTHREAD_CREATE        ((int (*)(uint32_t *, void *, void *(*)(void *), void *))LIBOBJ_ADDR(0x00101260u))
#define FN_PTHREAD_DETACH        ((int (*)(uint32_t))LIBOBJ_ADDR(0x000fecf4u))
#define FN_USLEEP                ((int (*)(uint32_t))LIBOBJ_ADDR(0x0010473cu))
#define FN_OSAL_VALLOC_MSG_WAIT  ((int (*)(uint32_t, uint32_t **, uint32_t, uint32_t))LIBOBJ_ADDR(0x001030a0u))
#define FN_OSAL_SND_MSG          ((int (*)(uint32_t, void *))LIBOBJ_ADDR(0x001047a4u))

#ifdef LIBOBJ_2021
/* ILCE-6400 FW 2.00 (2021 factory rev / 8.2.6.0, libObj.so 20,862,756 B). */
#define FN_GET_OBJ_HANDLE   ((void *(*)(uint32_t))LIBOBJ_ADDR(0x0037c4fbu))
#define OFF_WRITE_STILL_STR 0x010220b5u
#define OFF_WRITE_STILL_RET 0x008a74bdu
#else
/* ILCE-6400 FW 2.00 (2019 retail rev / 8.2.5.7, libObj.so 20,860,436 B). */
#define FN_GET_OBJ_HANDLE   ((void *(*)(uint32_t))LIBOBJ_ADDR(0x0037c573u))
#define OFF_WRITE_STILL_STR 0x01022075u
#define OFF_WRITE_STILL_RET 0x008a752du
#endif

#define OBJID_CAMERA        8u
#define MSG_CAT_CAMERA      0x3100u
#define MSG_ID_STEP_FOCUS   0x6530u
#define PARAM_STEP_DIR      0x9c40u
#define VAL_STEP_NEAR       0x68cu
#define VAL_STEP_FAR        0x68du

/* Native OSAL InfraInput queue 0x7A0020 key codes (verified in 2019 & 2021 libObj.so key table) */
#define OSAL_Q_INFRA_INPUT  0x007A0020u
#define OSAL_MSG_PHY_KEY    0x016A8471u
#define PHY_KEY_MENU        0x000001ABu  /* KEY_TACT_MENU */
#define PHY_KEY_S1          0x1A00000Du  /* KEY_REMOTE_S1 */
#define PHY_KEY_S2          0x1A00000Eu  /* KEY_REMOTE_S2 */

#define FB_LOG_PATH         "/tmp_bt/mods/focus_bracket.log"

__attribute__((section(".data"), used)) uint8_t fb_cfg[8] = {0};
__attribute__((section(".data"), used)) volatile uint32_t fb_running = 0;
__attribute__((section(".data"), used)) volatile uint32_t fb_worker_active = 0;
__attribute__((section(".data"), used)) volatile uint32_t fb_save_seq = 0;
__attribute__((section(".data"), used)) volatile uint32_t fb_shots_done = 0;
__attribute__((section(".data"), used)) volatile uint32_t fb_steps_done = 0;
__attribute__((section(".data"), used)) volatile int32_t  fb_last_step_rc = 0;

static long fb_sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static void fb_write_log(const char *tag, uint32_t a, uint32_t b, int32_t rc) {
    char buf[96];
    int n = 0;
    while (tag[n] && n < 40) { buf[n] = tag[n]; n++; }
    buf[n++] = ' ';
    static const char HEX[] = "0123456789abcdef";
    for (int s = 28; s >= 0; s -= 4) buf[n++] = HEX[(a >> s) & 0xf];
    buf[n++] = ' ';
    for (int s = 28; s >= 0; s -= 4) buf[n++] = HEX[(b >> s) & 0xf];
    buf[n++] = ' ';
    uint32_t urc = (uint32_t)rc;
    for (int s = 28; s >= 0; s -= 4) buf[n++] = HEX[(urc >> s) & 0xf];
    buf[n++] = '\n';
    int fd = (int)fb_sc3(5, (long)FB_LOG_PATH, 0x441 /* O_WRONLY|O_CREAT|O_APPEND */, 0644);
    if (fd >= 0) {
        fb_sc3(4, fd, (long)buf, n);
        fb_sc3(6, fd, 0, 0);
    }
}

static int send_phy_key(uint32_t phys, uint32_t state) {
    uint32_t *msg = (uint32_t *)0;
    if (FN_OSAL_VALLOC_MSG_WAIT(OSAL_Q_INFRA_INPUT, &msg, 0x10u, 1u) != 0 || !msg) {
        return -1;
    }
    msg[0] = phys;
    msg[1] = 0u;
    msg[2] = state;
    msg[3] = 0u;
    msg[-1] = OSAL_MSG_PHY_KEY;
    return FN_OSAL_SND_MSG(OSAL_Q_INFRA_INPUT, msg);
}

static int step_focus_once(int far) {
    void *cam = FN_GET_OBJ_HANDLE(OBJID_CAMERA);
    if (!cam) return -1;
    uint32_t cmd[4];
    uint32_t reply[4];
    uint32_t param[4];
    FN_OBJMSG_CTOR(cmd, MSG_CAT_CAMERA, MSG_ID_STEP_FOCUS);
    FN_OBJMSG_CTOR0(reply);
    FN_PARAM_INT_CTOR(param, far ? (int32_t)VAL_STEP_FAR : (int32_t)VAL_STEP_NEAR);
    FN_OBJMSG_ADDPARAM(cmd, PARAM_STEP_DIR, param);
    FN_PARAM_INT_DTOR(param);
    int rc = FN_ISSUE_CMD_SYNC(cam, cmd, reply);
    FN_OBJMSG_DTOR(reply);
    FN_OBJMSG_DTOR(cmd);
    fb_last_step_rc = rc;
    return rc;
}

static void step_focus_n(int far, uint32_t n) {
    for (uint32_t i = 0; i < n && fb_running; i++) {
        int rc = step_focus_once(far);
        fb_steps_done++;
        if (rc != 0) {
            fb_write_log("fb_step_err", (uint32_t)far, i, rc);
            break;
        }
        FN_USLEEP(40000u);
    }
}

static uint32_t map_step_width(uint32_t idx) {
    switch (idx) {
        case 0: return 1u;
        case 1: return 2u;
        case 2: return 4u;
        case 3: return 6u;
        case 4: return 8u;
        case 5: return 10u;
        default: return 4u;
    }
}

static uint32_t map_shots(uint32_t idx) {
    switch (idx) {
        case 0: return 5u;
        case 1: return 15u;
        case 2: return 35u;
        case 3: return 40u;
        case 4: return 60u;
        case 5: return 100u;
        default: return 35u;
    }
}

static uint32_t map_interval_ms(uint32_t idx) {
    switch (idx) {
        case 0: return 0u;
        case 1: return 1000u;
        case 2: return 2000u;
        case 3: return 3000u;
        case 4: return 5000u;
        case 5: return 10000u;
        default: return 0u;
    }
}

static void resolve_settings(uint32_t *step_w, uint32_t *shots, uint32_t *order, uint32_t *interval_ms) {
    uint32_t mode = fb_cfg[0];
    if (mode == 0u) {
        *step_w = 8u;
        *shots = 5u;
        *order = 0u;
        *interval_ms = 0u;
    } else if (mode == 1u) {
        *step_w = 2u;
        *shots = 40u;
        *order = fb_cfg[3] ? 1u : 0u;
        *interval_ms = 1000u;
    } else {
        *step_w = map_step_width(fb_cfg[1]);
        *shots = map_shots(fb_cfg[2]);
        *order = fb_cfg[3] ? 1u : 0u;
        *interval_ms = map_interval_ms(fb_cfg[4]);
    }
}

static void *fb_worker(void *arg) {
    (void)arg;
    uint32_t step_w, shots, order, interval_ms;
    resolve_settings(&step_w, &shots, &order, &interval_ms);
#ifdef LIBOBJ_2021
    fb_write_log("fb_start_21", (step_w << 16) | shots, (order << 16) | interval_ms, 0);
#else
    fb_write_log("fb_start_19", (step_w << 16) | shots, (order << 16) | interval_ms, 0);
#endif

    /* Close MENU via native InfraInput KEY_TACT_MENU and let Live View settle */
    int rc_m = send_phy_key(PHY_KEY_MENU, 1u);
    FN_USLEEP(60000u);
    send_phy_key(PHY_KEY_MENU, 0u);
    fb_write_log("fb_menu", PHY_KEY_MENU, 0u, rc_m);
    FN_USLEEP(900000u);

    for (uint32_t i = 0; i < shots && fb_running; i++) {
        uint32_t prev_seq = __atomic_load_n(&fb_save_seq, __ATOMIC_ACQUIRE);
        /* Remote shutter sequence via OSAL 0x7A0020: KEY_REMOTE_S1 -> KEY_REMOTE_S2 */
        int rc_s1 = send_phy_key(PHY_KEY_S1, 1u);
        FN_USLEEP(250000u);
        int rc_s2 = send_phy_key(PHY_KEY_S2, 1u);
        FN_USLEEP(120000u);
        send_phy_key(PHY_KEY_S2, 0u);
        FN_USLEEP(60000u);
        send_phy_key(PHY_KEY_S1, 0u);
        if (i == 0u) fb_write_log("fb_shot0", (uint32_t)rc_s1, (uint32_t)rc_s2, (int32_t)prev_seq);

        /* Wait up to 15s for WriteStillComp save completion */
        for (uint32_t w = 0; w < 150u && fb_running; w++) {
            if (__atomic_load_n(&fb_save_seq, __ATOMIC_ACQUIRE) != prev_seq) break;
            FN_USLEEP(100000u);
        }
        fb_shots_done = i + 1u;

        if (i + 1u >= shots || !fb_running) break;

        if (interval_ms > 0u) {
            uint32_t chunks = interval_ms / 100u;
            for (uint32_t c = 0; c < chunks && fb_running; c++) {
                FN_USLEEP(100000u);
            }
        }
        if (!fb_running) break;

        if (order == 0u) {
            step_focus_n(1, step_w);
        } else {
            int far = (i & 1u) ? 1 : 0;
            step_focus_n(far, (i + 1u) * step_w);
        }
    }

    fb_write_log("fb_done", fb_shots_done, fb_steps_done, fb_last_step_rc);
    if (fb_running) {
        /* Auto-reset Tab 7 toggle back to OFF on natural sequence completion */
        g_self_off = DOFF_MAGIC;
    }
    fb_running = 0u;
    __atomic_store_n(&fb_worker_active, 0u, __ATOMIC_RELEASE);
    return (void *)0;
}

static uint32_t resolve_libobj_base(void) {
    if (g_libobj_base != 0u) return g_libobj_base;
    int fd = (int)fb_sc3(5, (long)"/proc/self/maps", 0 /* O_RDONLY */, 0);
    if (fd < 0) return 0u;
    char buf[512];
    char line[256];
    int lpos = 0;
    uint32_t found = 0u;
    for (;;) {
        long n = fb_sc3(3, fd, (long)buf, sizeof(buf));
        if (n <= 0) break;
        for (long i = 0; i < n; i++) {
            char c = buf[i];
            if (c == '\n') {
                line[lpos] = '\0';
                for (int j = 0; j + 9 <= lpos; j++) {
                    if (line[j] == 'l' && line[j+1] == 'i' && line[j+2] == 'b' &&
                        line[j+3] == 'O' && line[j+4] == 'b' && line[j+5] == 'j' &&
                        line[j+6] == '.' && line[j+7] == 's' && line[j+8] == 'o') {
                        uint32_t addr = 0u;
                        for (int k = 0; k < lpos && line[k] != '-'; k++) {
                            char h = line[k];
                            uint32_t d = 0u;
                            if (h >= '0' && h <= '9') d = (uint32_t)(h - '0');
                            else if (h >= 'a' && h <= 'f') d = (uint32_t)(h - 'a' + 10);
                            else if (h >= 'A' && h <= 'F') d = (uint32_t)(h - 'A' + 10);
                            else break;
                            addr = (addr << 4) | d;
                        }
                        if (addr != 0u) { found = addr; break; }
                    }
                }
                if (found != 0u) break;
                lpos = 0;
            } else if (lpos < (int)sizeof(line) - 1) {
                line[lpos++] = c;
            }
        }
        if (found != 0u) break;
    }
    fb_sc3(6, fd, 0, 0);
    if (found != 0u) g_libobj_base = found;
    return found;
}

__attribute__((used)) uint32_t fb_mark_saved_and_get_ret(void) {
    __atomic_add_fetch(&fb_save_seq, 1u, __ATOMIC_SEQ_CST);
    uint32_t base = resolve_libobj_base();
    return base ? (base + OFF_WRITE_STILL_RET) : 0u;
}

__attribute__((used)) uint32_t fb_get_str_addr(void) {
    uint32_t base = resolve_libobj_base();
    return base ? (base + OFF_WRITE_STILL_STR) : 0u;
}

/* Replays WriteStillComp prologue (2de9f04f 0d46 f549 8fb0 0446 7944 04af) with
 * strict 8-byte AAPCS stack alignment around both C helpers and resumes at +0x10. */
__attribute__((naked, used)) void fb_write_still_hook(void) {
    __asm__ volatile (
        "push {r0, r1, r2, r3, r12, lr}\n"       /* 6 regs = 24 B (8-byte aligned) */
        "bl fb_mark_saved_and_get_ret\n"
        "str r0, [sp, #16]\n"                    /* stash resume target into r12 slot */
        "pop {r0, r1, r2, r3, r12, lr}\n"
        "stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, fp, lr}\n"  /* 36 B */
        "mov r5, r1\n"
        "sub sp, #60\n"                          /* 36 + 60 = 96 B (8-byte aligned) */
        "mov r4, r0\n"
        "add r7, sp, #16\n"
        "push {r0, r2, r3, r4, r12, lr}\n"       /* 6 regs = 24 B (8-byte aligned) */
        "bl fb_get_str_addr\n"
        "mov r1, r0\n"
        "pop {r0, r2, r3, r4, r12, lr}\n"
        "bx r12\n"
    );
}

static void sync_cfg(void) {
    for (uint32_t i = 0; i < 5u; i++) {
        fb_cfg[i] = __smod_bss[i];
    }
}

__attribute__((used)) void fb_on(int on) {
    (void)on;
    sync_cfg();
    g_self_off = 0u;
    if (resolve_libobj_base() == 0u) {
        fb_write_log("fb_nolibobj", 0u, 0u, -1);
        return;
    }
    if (__atomic_load_n(&fb_worker_active, __ATOMIC_ACQUIRE) || fb_running) return;
    fb_running = 1u;
    __atomic_store_n(&fb_worker_active, 1u, __ATOMIC_RELEASE);
    fb_shots_done = 0u;
    fb_steps_done = 0u;
    fb_last_step_rc = 0;
    uint32_t tid = 0;
    if (FN_PTHREAD_CREATE(&tid, (void *)0, fb_worker, (void *)0) != 0) {
        fb_running = 0u;
        __atomic_store_n(&fb_worker_active, 0u, __ATOMIC_RELEASE);
        fb_write_log("fb_pthread_err", 0u, 0u, -1);
        return;
    }
    FN_PTHREAD_DETACH(tid);
}

__attribute__((used)) void fb_off(int on) {
    (void)on;
    fb_running = 0u;
    g_self_off = 0u;
    fb_write_log("fb_off", fb_shots_done, fb_steps_done, fb_last_step_rc);
}

__attribute__((used)) void fb_cfg_changed(int reason) {
    (void)reason;
    sync_cfg();
}
