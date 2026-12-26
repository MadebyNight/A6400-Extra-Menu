/* A6100_PP_Unlock.mod (r3) — 100% RAM-Only Picture Profile (S-Log2/3/HLG) + Gamma Display Assist
 * Unlock for Sony ILCE-6100 FW 1.00 (2019 & 2021 dual-batch universal).
 *
 * Zero /usr writes, zero CautionConfig.so flash edits, zero code hooks (hooks=0).
 * Mechanism (fail-closed, fully reversible on OFF):
 *   1. Reads /proc/self/maps to obtain CautionConfig.so, viewUnified2.so, viewUnified4.so,
 *      and viewUnified7.so rw-p + contiguous anonymous BSS ranges.
 *   2. Detects 2019 (CautionConfig.so = 12,078,712 B) vs 2021 (12,078,652 B) revision.
 *   3. Scans ALL FOUR libraries (viewUnified2/4/7 + CautionConfig root registry/GOT) for exact
 *      4-byte pointers to SoftSkin (old_pp) and SelfTimerPortrait (old_gam) and redirects them
 *      to PictureProfile (new_pp) and SLogDispAssist (new_gam).
 *   4. Performs E9102 40-byte in-place CmnViewSettingNode object clone in CautionConfig.so .bss
 *      (old_pp <- new_pp, old_gam <- new_gam, preserving live parent/layer_depth when attached)
 *      so EVERY already-built heap Menu tree & Fn/CustomKey node immediately behaves as PP / Gamma!
 *   5. Checks viewUnified2.so + 0x413940 (setPictureProfileValidInfo) GOT literals (fail-closed)
 *      and sets live s_pictureProfileValidInfo flag to 1 (restored on OFF).
 *
 * Log: /tmp_bt/mods/pp_unlock.log  |  Persist: /tmp/a6400-pp.cfg (default OFF until enabled)
 */
#include <stdint.h>

#define PP_MAGIC      0x50503633u /* "36PP" (r3) */
#define MAX_PP_SLOTS  128u
#define MAX_GM_SLOTS  64u
#define NODE_WORDS    10u         /* sizeof(CmnViewSettingNode) == 0x28 == 40 bytes */
#define LOG_PATH      "/tmp_bt/mods/pp_unlock.log"
#define PERSIST_CFG   "/tmp/a6400-pp.cfg"

/* Verified ILCE-6100 FW 1.00 CautionConfig.so sizes & node .bss offsets */
#define CC_SZ_2019        12078712u
#define CC_SZ_2021        12078652u

#define OFF_SOFTSKIN_19   0x00c5b5d8u
#define OFF_PP_19         0x00c5d540u
#define OFF_GAM_OLD_19    0x00c5d068u
#define OFF_GAM_NEW_19    0x00c5ca00u

#define OFF_SOFTSKIN_21   0x00c5b5c8u
#define OFF_PP_21         0x00c5d530u
#define OFF_GAM_OLD_21    0x00c5d058u
#define OFF_GAM_NEW_21    0x00c5c9f0u

/* E9101 / PR #1270: CmnForUseMultipleViewStatus::setPictureProfileValidInfo(bool) */
#define VU_SET_PP_VALID   0x00413940u
#define PP_W50_EXP        0x00531d60u
#define PP_W54_EXP        0x00003e30u

struct pp_state {
    uint32_t magic;
    uint32_t enabled;
    uint32_t cc_sz;
    uint32_t old_pp;
    uint32_t new_pp;
    uint32_t old_gam;
    uint32_t new_gam;
    uint32_t pp_cnt;
    uint32_t gm_cnt;
    uint32_t pp_cloned;
    uint32_t gm_cloned;
    uint32_t flag_addr;
    uint32_t flag_orig;
    uint32_t flag_patched;
    uint32_t pp_node_orig[NODE_WORDS];
    uint32_t gm_node_orig[NODE_WORDS];
    uint32_t pp_slots[MAX_PP_SLOTS];
    uint32_t gm_slots[MAX_GM_SLOTS];
};
_Static_assert(sizeof(struct pp_state) <= 1024u, "pp_state exceeds --bss 1024");

extern uint8_t __smod_bss[] __attribute__((visibility("hidden"), aligned(4)));
#define ST ((volatile struct pp_state *)__builtin_assume_aligned((void *)__smod_bss, 4))

static long sc3(long n, long a, long b, long c) {
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static uint32_t get_file_size(const char *path) {
    int fd = (int)sc3(5 /* open */, (long)path, 0 /* O_RDONLY */, 0);
    if (fd < 0) return 0u;
    long sz = sc3(19 /* lseek */, fd, 0, 2 /* SEEK_END */);
    sc3(6 /* close */, fd, 0, 0);
    return (sz > 0) ? (uint32_t)sz : 0u;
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

static int parse_hex(const char *s, int len, int *pos, uint32_t *out) {
    uint32_t v = 0u;
    int got = 0;
    int i = *pos;
    while (i < len) {
        char c = s[i];
        uint32_t d;
        if (c >= '0' && c <= '9') d = (uint32_t)(c - '0');
        else if (c >= 'a' && c <= 'f') d = (uint32_t)(c - 'a' + 10);
        else if (c >= 'A' && c <= 'F') d = (uint32_t)(c - 'A' + 10);
        else break;
        v = (v << 4) | d;
        got = 1;
        i++;
    }
    *pos = i;
    *out = v;
    return got;
}

typedef struct {
    uint32_t cc_base;
    uint32_t cc_rw_lo, cc_rw_hi;
    uint32_t vu2_rx_base;
    uint32_t vu2_rw_lo, vu2_rw_hi;
    uint32_t vu4_rw_lo, vu4_rw_hi;
    uint32_t vu7_rw_lo, vu7_rw_hi;
} MapInfo;

static int line_has_path(const char *line, int llen) {
    for (int i = 0; i < llen; i++) {
        if (line[i] == '/' || line[i] == '[') return 1;
    }
    return 0;
}

static void merge_anon(uint32_t lo, uint32_t hi, uint32_t *rw_lo, uint32_t *rw_hi) {
    if (*rw_hi && lo == *rw_hi && (hi - *rw_lo) <= 0x00800000u) {
        *rw_hi = hi;
    }
}

static void parse_maps_line(const char *line, int llen, MapInfo *mi) {
    int p = 0;
    uint32_t lo = 0u, hi = 0u;
    if (!parse_hex(line, llen, &p, &lo)) return;
    if (p >= llen || line[p] != '-') return;
    p++;
    if (!parse_hex(line, llen, &p, &hi)) return;
    if (p + 5 >= llen || line[p] != ' ') return;
    p++;
    char perm_r = line[p];
    char perm_w = line[p + 1];
    char perm_x = line[p + 2];

    if (str_contains(line, llen, "/CautionConfig.so")) {
        if (perm_r == 'r' && perm_x == 'x' && !mi->cc_base) mi->cc_base = lo;
        else if (perm_r == 'r' && perm_w == 'w' && perm_x == '-' && !mi->cc_rw_lo) {
            mi->cc_rw_lo = lo; mi->cc_rw_hi = hi;
        }
        return;
    }
    if (str_contains(line, llen, "/viewUnified2.so")) {
        if (perm_r == 'r' && perm_x == 'x' && !mi->vu2_rx_base) mi->vu2_rx_base = lo;
        else if (perm_r == 'r' && perm_w == 'w' && perm_x == '-' && !mi->vu2_rw_lo) {
            mi->vu2_rw_lo = lo; mi->vu2_rw_hi = hi;
        }
        return;
    }
    if (str_contains(line, llen, "/viewUnified4.so")) {
        if (perm_r == 'r' && perm_w == 'w' && perm_x == '-' && !mi->vu4_rw_lo) {
            mi->vu4_rw_lo = lo; mi->vu4_rw_hi = hi;
        }
        return;
    }
    if (str_contains(line, llen, "/viewUnified7.so")) {
        if (perm_r == 'r' && perm_w == 'w' && perm_x == '-' && !mi->vu7_rw_lo) {
            mi->vu7_rw_lo = lo; mi->vu7_rw_hi = hi;
        }
        return;
    }

    /* Merge immediately contiguous anonymous rw-p BSS (00000000 00:00 0, no path) */
    if (perm_r == 'r' && perm_w == 'w' && perm_x == '-' && !line_has_path(line, llen)) {
        merge_anon(lo, hi, &mi->vu2_rw_lo, &mi->vu2_rw_hi);
        merge_anon(lo, hi, &mi->vu4_rw_lo, &mi->vu4_rw_hi);
        merge_anon(lo, hi, &mi->vu7_rw_lo, &mi->vu7_rw_hi);
        merge_anon(lo, hi, &mi->cc_rw_lo,  &mi->cc_rw_hi);
    }
}

static void find_maps(MapInfo *mi) {
    uint32_t *z = (uint32_t *)mi;
    for (uint32_t i = 0u; i < sizeof(MapInfo) / 4u; i++) z[i] = 0u;
    int fd = (int)sc3(5, (long)"/proc/self/maps", 0, 0);
    if (fd < 0) return;
    char chunk[256];
    char line[256];
    int llen = 0;
    for (;;) {
        long r = sc3(3, fd, (long)chunk, (long)sizeof(chunk));
        if (r <= 0) break;
        for (long i = 0; i < r; i++) {
            char ch = chunk[i];
            if (ch == '\n' || llen >= (int)sizeof(line) - 1) {
                line[llen] = '\0';
                parse_maps_line(line, llen, mi);
                llen = 0;
            } else {
                line[llen++] = ch;
            }
        }
    }
    if (llen > 0) {
        line[llen] = '\0';
        parse_maps_line(line, llen, mi);
    }
    sc3(6, fd, 0, 0);
}

static char *put_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *put_hex(char *p, uint32_t v) {
    static const char hx[] = "0123456789abcdef";
    for (int sh = 28; sh >= 0; sh -= 4) *p++ = hx[(v >> sh) & 0xfu];
    return p;
}

static char *put_dec(char *p, uint32_t v) {
    char t[12];
    int n = 0;
    if (v == 0u) { *p++ = '0'; return p; }
    while (v > 0u && n < 12) {
        uint32_t q = v / 10u;
        t[n++] = (char)('0' + (v - q * 10u));
        v = q;
    }
    while (n > 0) *p++ = t[--n];
    return p;
}

static void write_file(const char *path, const void *buf, uint32_t len) {
    int fd = (int)sc3(5, (long)path, 0x241 /* O_WRONLY|O_CREAT|O_TRUNC */, 0644);
    if (fd >= 0) {
        sc3(4, fd, (long)buf, (long)len);
        sc3(6, fd, 0, 0);
    }
}

static void save_persist(uint8_t on) {
    uint8_t b[16];
    for (int i = 0; i < 16; i++) b[i] = 0u;
    b[0] = 'P'; b[1] = 'P'; b[2] = '6'; b[3] = '1';
    b[4] = 1u;
    b[5] = on ? 1u : 0u;
    b[6] = (uint8_t)(b[5] ^ 0x5au);
    write_file(PERSIST_CFG, b, 16u);
}

static int load_persist_on(void) {
    int fd = (int)sc3(5, (long)PERSIST_CFG, 0, 0);
    if (fd < 0) return 0;
    uint8_t b[16];
    long r = sc3(3, fd, (long)b, 16);
    sc3(6, fd, 0, 0);
    if (r >= 7 && b[0] == 'P' && b[1] == 'P' && b[2] == '6' && b[3] == '1' &&
        b[4] == 1u && b[5] <= 1u && b[6] == (uint8_t)(b[5] ^ 0x5au)) {
        return (int)b[5];
    }
    return 0;
}

static int is_valid_node_obj(uint32_t addr, uint32_t cc_rw_lo, uint32_t cc_rw_hi) {
    if (!addr || (addr & 3u) != 0u) return 0;
    if (addr < cc_rw_lo || addr + NODE_WORDS * 4u > cc_rw_hi) return 0;
    const volatile uint32_t *n = (const volatile uint32_t *)(uintptr_t)addr;
    uint32_t vt = n[0];
    uint32_t pr = n[3];
    if (vt < 0x04000000u || (vt & 3u) != 0u) return 0;
    if (pr < 0x04000000u || (pr & 3u) != 0u) return 0;
    return 1;
}

static uint32_t clone_node_40b(uint32_t dst_addr, uint32_t src_addr,
                               uint32_t cc_rw_lo, uint32_t cc_rw_hi,
                               volatile uint32_t *save_buf) {
    if (!is_valid_node_obj(dst_addr, cc_rw_lo, cc_rw_hi)) return 0u;
    if (!is_valid_node_obj(src_addr, cc_rw_lo, cc_rw_hi)) return 0u;
    volatile uint32_t *d = (volatile uint32_t *)(uintptr_t)dst_addr;
    const volatile uint32_t *s = (const volatile uint32_t *)(uintptr_t)src_addr;
    uint32_t keep_parent = (d[4] != 0u && s[4] == 0u) ? 1u : 0u;
    for (uint32_t i = 0u; i < NODE_WORDS; i++) {
        save_buf[i] = d[i];
    }
    for (uint32_t i = 0u; i < NODE_WORDS; i++) {
        uint32_t w = s[i];
        if (keep_parent && (i == 4u || i == 5u)) w = save_buf[i];
        d[i] = w;
    }
    return 1u;
}

static int in_node_box(uint32_t a, uint32_t base) {
    return (a >= base && a < base + NODE_WORDS * 4u);
}

static void scan_range(uint32_t lo, uint32_t hi,
                       uint32_t old_pp, uint32_t new_pp,
                       uint32_t old_gam, uint32_t new_gam,
                       int skip_nodes,
                       uint32_t *pp_found, uint32_t *gm_found,
                       uint32_t *seg_hits) {
    if (!lo || hi <= lo || (hi - lo) > 0x00800000u) return;
    for (uint32_t a = lo; a + 4u <= hi; a += 4u) {
        if (skip_nodes &&
            (in_node_box(a, old_pp) || in_node_box(a, new_pp) ||
             in_node_box(a, old_gam) || in_node_box(a, new_gam))) {
            continue;
        }
        uint32_t w = *(const volatile uint32_t *)(uintptr_t)a;
        if (w == old_pp) {
            if (*pp_found < MAX_PP_SLOTS) ST->pp_slots[*pp_found] = a;
            (*pp_found)++;
            if (seg_hits) (*seg_hits)++;
        } else if (w == old_gam) {
            if (*gm_found < MAX_GM_SLOTS) ST->gm_slots[*gm_found] = a;
            (*gm_found)++;
        }
    }
}

static void restore_all(void) {
    /* 1. Restore cloned 40-byte node objects in CautionConfig.so .bss FIRST */
    if (ST->pp_cloned && ST->old_pp) {
        volatile uint32_t *d = (volatile uint32_t *)(uintptr_t)ST->old_pp;
        for (uint32_t i = 0u; i < NODE_WORDS; i++) d[i] = ST->pp_node_orig[i];
    }
    if (ST->gm_cloned && ST->old_gam) {
        volatile uint32_t *d = (volatile uint32_t *)(uintptr_t)ST->old_gam;
        for (uint32_t i = 0u; i < NODE_WORDS; i++) d[i] = ST->gm_node_orig[i];
    }
    /* 2. Restore patched pointer slots across vu2/vu4/vu7/cc */
    uint32_t pp_n = ST->pp_cnt;
    if (pp_n > MAX_PP_SLOTS) pp_n = MAX_PP_SLOTS;
    for (uint32_t i = 0u; i < pp_n; i++) {
        uint32_t addr = ST->pp_slots[i];
        if (addr && *(volatile uint32_t *)(uintptr_t)addr == ST->new_pp) {
            *(volatile uint32_t *)(uintptr_t)addr = ST->old_pp;
        }
    }
    uint32_t gm_n = ST->gm_cnt;
    if (gm_n > MAX_GM_SLOTS) gm_n = MAX_GM_SLOTS;
    for (uint32_t i = 0u; i < gm_n; i++) {
        uint32_t addr = ST->gm_slots[i];
        if (addr && *(volatile uint32_t *)(uintptr_t)addr == ST->new_gam) {
            *(volatile uint32_t *)(uintptr_t)addr = ST->old_gam;
        }
    }
    /* 3. Restore s_pictureProfileValidInfo */
    if (ST->flag_patched && ST->flag_addr) {
        *(volatile uint8_t *)(uintptr_t)ST->flag_addr = (uint8_t)ST->flag_orig;
    }
    ST->pp_cnt = 0u;
    ST->gm_cnt = 0u;
    ST->pp_cloned = 0u;
    ST->gm_cloned = 0u;
    ST->flag_patched = 0u;
    ST->enabled = 0u;
    __sync_synchronize();
}

static void log_err(const char *tag, uint32_t cc_sz, const MapInfo *mi) {
    char b[160];
    char *p = b;
    p = put_str(p, tag);
    p = put_str(p, " sz="); p = put_dec(p, cc_sz);
    if (mi) {
        p = put_str(p, " cc=");  p = put_hex(p, mi->cc_base);
        p = put_str(p, "..");    p = put_hex(p, mi->cc_rw_hi);
        p = put_str(p, " vrw="); p = put_hex(p, mi->vu2_rw_lo);
        p = put_str(p, "..");    p = put_hex(p, mi->vu2_rw_hi);
    }
    *p++ = '\n';
    write_file(LOG_PATH, b, (uint32_t)(p - b));
}

static void apply_unlock(void) {
    uint32_t cc_sz = get_file_size("/usr/lib/CautionConfig.so");
    uint32_t ss_off = 0u, pp_off = 0u, gm_old_off = 0u, gm_new_off = 0u;
    if (cc_sz == CC_SZ_2019) {
        ss_off = OFF_SOFTSKIN_19; pp_off = OFF_PP_19;
        gm_old_off = OFF_GAM_OLD_19; gm_new_off = OFF_GAM_NEW_19;
    } else if (cc_sz == CC_SZ_2021) {
        ss_off = OFF_SOFTSKIN_21; pp_off = OFF_PP_21;
        gm_old_off = OFF_GAM_OLD_21; gm_new_off = OFF_GAM_NEW_21;
    } else {
        log_err("pp_fail_sz", cc_sz, (const MapInfo *)0);
        return;
    }

    MapInfo mi;
    find_maps(&mi);
    if (!mi.cc_base || !mi.cc_rw_lo || !mi.cc_rw_hi || !mi.vu2_rx_base ||
        !mi.vu2_rw_lo || mi.vu2_rw_hi <= mi.vu2_rw_lo || (mi.vu2_rw_hi - mi.vu2_rw_lo) > 0x00800000u) {
        log_err("pp_fail_maps", cc_sz, &mi);
        return;
    }

    uint32_t old_pp  = mi.cc_base + ss_off;
    uint32_t new_pp  = mi.cc_base + pp_off;
    uint32_t old_gam = mi.cc_base + gm_old_off;
    uint32_t new_gam = mi.cc_base + gm_new_off;

    if (old_pp < mi.cc_rw_lo || old_pp + 40u > mi.cc_rw_hi ||
        new_pp < mi.cc_rw_lo || new_pp + 40u > mi.cc_rw_hi ||
        old_gam < mi.cc_rw_lo || old_gam + 40u > mi.cc_rw_hi ||
        new_gam < mi.cc_rw_lo || new_gam + 40u > mi.cc_rw_hi) {
        log_err("pp_fail_cc_rng", cc_sz, &mi);
        return;
    }

    /* Snapshot diagnostic headers of new_pp & old_pp before mutating */
    const volatile uint32_t *pp_obj = (const volatile uint32_t *)(uintptr_t)new_pp;
    const volatile uint32_t *ss_obj = (const volatile uint32_t *)(uintptr_t)old_pp;
    uint32_t ppn_vt = pp_obj[0], ppn_cnt = pp_obj[2], ppn_pr = pp_obj[3];
    uint32_t ssn_vt = ss_obj[0], ssn_par = ss_obj[4];

    ST->cc_sz   = cc_sz;
    ST->old_pp  = old_pp;
    ST->new_pp  = new_pp;
    ST->old_gam = old_gam;
    ST->new_gam = new_gam;

    /* Pass 1: Read-only scan across viewUnified2, viewUnified4, viewUnified7, and CautionConfig */
    uint32_t pp_found = 0u, gm_found = 0u;
    uint32_t vu2_h = 0u, vu4_h = 0u, vu7_h = 0u, cc_h = 0u;
    scan_range(mi.vu2_rw_lo, mi.vu2_rw_hi, old_pp, new_pp, old_gam, new_gam, 0, &pp_found, &gm_found, &vu2_h);
    scan_range(mi.vu4_rw_lo, mi.vu4_rw_hi, old_pp, new_pp, old_gam, new_gam, 0, &pp_found, &gm_found, &vu4_h);
    scan_range(mi.vu7_rw_lo, mi.vu7_rw_hi, old_pp, new_pp, old_gam, new_gam, 0, &pp_found, &gm_found, &vu7_h);
    scan_range(mi.cc_rw_lo,  mi.cc_rw_hi,  old_pp, new_pp, old_gam, new_gam, 1, &pp_found, &gm_found, &cc_h);

    uint32_t pp_written = 0u;
    if (pp_found >= 1u && pp_found <= MAX_PP_SLOTS) {
        for (uint32_t i = 0u; i < pp_found; i++) {
            *(volatile uint32_t *)(uintptr_t)ST->pp_slots[i] = new_pp;
        }
        pp_written = pp_found;
    }
    ST->pp_cnt = pp_written;

    uint32_t gm_written = 0u;
    if (gm_found >= 4u && gm_found <= MAX_GM_SLOTS) {
        for (uint32_t i = 0u; i < gm_found; i++) {
            *(volatile uint32_t *)(uintptr_t)ST->gm_slots[i] = new_gam;
        }
        gm_written = gm_found;
    }
    ST->gm_cnt = gm_written;

    /* Pass 2: E9102 40-byte in-place Node object clone (transforms ALL cached heap Menu/Fn nodes!) */
    uint32_t nc_pp = clone_node_40b(old_pp,  new_pp,  mi.cc_rw_lo, mi.cc_rw_hi, ST->pp_node_orig);
    uint32_t nc_gm = clone_node_40b(old_gam, new_gam, mi.cc_rw_lo, mi.cc_rw_hi, ST->gm_node_orig);
    ST->pp_cloned = nc_pp;
    ST->gm_cloned = nc_gm;

    /* Pass 3: PR #1270 s_pictureProfileValidInfo = 1 (fail-closed GOT check) */
    uint32_t flg_ok = 0u;
    uint32_t fn = mi.vu2_rx_base + VU_SET_PP_VALID;
    uint32_t w50 = *(const volatile uint32_t *)(uintptr_t)(fn + 0x10u);
    uint32_t w54 = *(const volatile uint32_t *)(uintptr_t)(fn + 0x14u);
    if (w50 == PP_W50_EXP && w54 == PP_W54_EXP) {
        uint32_t got_base = (fn + 8u) + w50;
        uint32_t faddr = *(const volatile uint32_t *)(uintptr_t)(got_base + w54);
        if (faddr >= mi.vu2_rw_lo && faddr < mi.vu2_rw_hi) {
            ST->flag_addr = faddr;
            ST->flag_orig = *(const volatile uint8_t *)(uintptr_t)faddr;
            *(volatile uint8_t *)(uintptr_t)faddr = 1u;
            ST->flag_patched = 1u;
            flg_ok = 1u;
        }
    }

    ST->enabled = (pp_written > 0u || nc_pp > 0u || flg_ok > 0u) ? 1u : 0u;
    __sync_synchronize();

    char b[256];
    char *p = b;
    p = put_str(p, "pp_on_r3 sz="); p = put_dec(p, cc_sz);
    p = put_str(p, " pp=");  p = put_dec(p, pp_written); *p++ = '/'; p = put_dec(p, pp_found);
    p = put_str(p, " (v2="); p = put_dec(p, vu2_h);
    p = put_str(p, ",v4=");  p = put_dec(p, vu4_h);
    p = put_str(p, ",v7=");  p = put_dec(p, vu7_h);
    p = put_str(p, ",cc=");  p = put_dec(p, cc_h); *p++ = ')';
    p = put_str(p, " gm=");  p = put_dec(p, gm_written); *p++ = '/'; p = put_dec(p, gm_found);
    p = put_str(p, " nc=");  p = put_dec(p, nc_pp); *p++ = '/'; p = put_dec(p, nc_gm);
    p = put_str(p, " flg="); p = put_dec(p, flg_ok);
    p = put_str(p, " ppn="); p = put_hex(p, ppn_vt); *p++ = ':'; p = put_dec(p, ppn_cnt); *p++ = ':'; p = put_hex(p, ppn_pr);
    p = put_str(p, " ssn="); p = put_hex(p, ssn_vt); *p++ = ':'; p = put_hex(p, ssn_par);
    *p++ = '\n';
    write_file(LOG_PATH, b, (uint32_t)(p - b));
}

__attribute__((section(".text.pp_on"), used))
int pp_on(int reason) {
    if (ST->magic != PP_MAGIC) {
        volatile uint32_t *p = (volatile uint32_t *)ST;
        for (uint32_t i = 0u; i < sizeof(struct pp_state) / 4u; i++) p[i] = 0u;
        ST->magic = PP_MAGIC;
    }
    if (reason == 3 && !load_persist_on()) {
        log_err("pp_boot_off", 0u, (const MapInfo *)0);
        return 0;
    }
    if (!ST->enabled) {
        apply_unlock();
    }
    if (reason == 1 || reason == 2) save_persist(1u);
    return 0;
}

__attribute__((section(".text.pp_off"), used))
int pp_off(int reason) {
    (void)reason;
    if (ST->magic == PP_MAGIC && ST->enabled) {
        restore_all();
    }
    save_persist(0u);
    log_err("pp_off_r3", ST->cc_sz, (const MapInfo *)0);
    return 0;
}
