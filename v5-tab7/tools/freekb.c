/* freekb.c — Tiny static ARM musl utility bundled in a6400-film-boot-v15.tar:
 *   Mode 1 (default): freekb.elf [path]
 *     Prints available free KiB of [path] (default "/tmp") via statvfs() for nflasha10 flash shield.
 *   Mode 2 (V5.4 Option A SD Guard): freekb.elf --sd-guard [optional_dev_or_img]
 *     Strictly read-only (O_RDONLY, zero mount, zero write, zero ioctl) SD card presence & root
 *     killswitch checker supporting exFAT (64-bit), FAT32 (+ VFAT LFN), FAT16, MBR, and GPT.
 *     Exit codes:
 *       0  = Valid SD card present and NO killswitch file -> proceed with Tab 7 boot
 *       10 = Killswitch file found in SD root (A6400_OFF / A6400_OFF.txt / A6400OFF / DISABLE_HOOK)
 *       11 = No readable SD card detected
 *       12 = Filesystem read/format/scan-limit error; skip injection
 */
#define _FILE_OFFSET_BITS 64
#include <dirent.h>
#include <fcntl.h>
#include <stdint.h>
#include <string.h>
#include <sys/statvfs.h>
#include <time.h>
#include <unistd.h>

static void write_str(const char *s) {
    ssize_t written = write(1, s, strlen(s));
    (void)written;
}

static void write_u64(uint64_t v) {
    char buf[24];
    int i = 23;
    buf[i] = '\n';
    if (v == 0) {
        buf[--i] = '0';
    } else {
        while (v > 0 && i > 0) {
            buf[--i] = (char)('0' + (v % 10u));
            v /= 10u;
        }
    }
    ssize_t written = write(1, buf + i, (size_t)(24 - i));
    (void)written;
}

/* ---------------- Strictly Read-Only Raw Block-Device SD Guard ---------------- */

static uint16_t rd16_le(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t rd32_le(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint64_t rd64_le(const uint8_t *p) {
    return (uint64_t)rd32_le(p) | ((uint64_t)rd32_le(p + 4) << 32);
}

static char ascii_up(char c) {
    return (c >= 'a' && c <= 'z') ? (char)(c - 32) : c;
}

static int ascii_ieq(const char *a, const char *b) {
    while (*a && *b) {
        if (ascii_up(*a) != ascii_up(*b)) return 0;
        a++; b++;
    }
    return *a == '\0' && *b == '\0';
}

static int is_kill_name(const char *name) {
    if (!name || !name[0]) return 0;
    return ascii_ieq(name, "A6400_OFF") ||
           ascii_ieq(name, "A6400_OFF.TXT") ||
           ascii_ieq(name, "A6400OFF") ||
           ascii_ieq(name, "A6400OFF.TXT") ||
           ascii_ieq(name, "DISABLE_HOOK") ||
           ascii_ieq(name, "DISABLE_HOOK.TXT");
}

static int raw_read_exact(int fd, uint64_t off, uint8_t *dst, uint32_t len) {
    uint8_t sec[512];
    uint32_t done = 0u;
    while (done < len) {
        uint64_t cur = off + done;
        uint64_t sec_base = cur & ~511ULL;
        uint32_t sec_off = (uint32_t)(cur & 511ULL);
        uint32_t rem = len - done;
        if (sec_off == 0u && rem >= 512u) {
            uint32_t chunk = rem & ~511u;
            uint32_t got = 0u;
            while (got < chunk) {
                ssize_t r = pread(fd, dst + done + got, chunk - got, (off_t)(sec_base + got));
                if (r <= 0) return 0;
                got += (uint32_t)r;
            }
            done += chunk;
        } else {
            uint32_t got = 0u;
            while (got < 512u) {
                ssize_t r = pread(fd, sec + got, 512u - got, (off_t)(sec_base + got));
                if (r <= 0) return 0;
                got += (uint32_t)r;
            }
            uint32_t take = 512u - sec_off;
            if (take > rem) take = rem;
            memcpy(dst + done, sec + sec_off, take);
            done += take;
        }
    }
    return 1;
}

static uint32_t exfat_next_clus(int fd, uint64_t fat_off, uint32_t clus_cnt, uint32_t cur) {
    uint8_t b4[4];
    if (!raw_read_exact(fd, fat_off + (uint64_t)cur * 4ULL, b4, 4u)) return UINT32_MAX;
    uint32_t nxt = rd32_le(b4);
    if (nxt >= 0xfffffff8u) return 0u;
    return (nxt >= 2u && (uint64_t)nxt < (uint64_t)clus_cnt + 2u) ? nxt : UINT32_MAX;
}

static int scan_exfat_root_kill(int fd, uint64_t part_off, const uint8_t *vbr) {
    uint8_t sec_sh = vbr[108], spc_sh = vbr[109];
    if (sec_sh < 9u || sec_sh > 12u || (uint32_t)sec_sh + spc_sh > 25u) return -1;
    uint32_t clus_shift = (uint32_t)sec_sh + (uint32_t)spc_sh;
    uint32_t clus_bytes = 1u << clus_shift;
    uint64_t fat_off  = part_off + ((uint64_t)rd32_le(vbr + 80) << sec_sh);
    uint64_t heap_off = part_off + ((uint64_t)rd32_le(vbr + 88) << sec_sh);
    uint32_t clus_cnt = rd32_le(vbr + 92);
    uint32_t cl = rd32_le(vbr + 96);
    if (cl < 2u || clus_cnt == 0u || clus_cnt > 0xfffffff5u || cl >= clus_cnt + 2u) return -1;

    uint8_t io[4096];
    uint32_t rem_sec = 0u, nlen = 0u;
    int seen_c0 = 0;
    char fname[64];
    fname[0] = '\0';

    for (uint32_t ci = 0; ci < 16u && cl >= 2u && cl < clus_cnt + 2u; ci++) {
        uint64_t cl_off = heap_off + ((uint64_t)(cl - 2u) << clus_shift);
        uint32_t max_bytes = clus_bytes > 65536u ? 65536u : clus_bytes;
        for (uint32_t off = 0; off < max_bytes; off += 4096u) {
            uint32_t chunk = max_bytes - off;
            if (chunk > 4096u) chunk = 4096u;
            if (!raw_read_exact(fd, cl_off + off, io, chunk)) return -1;
            for (uint32_t pos = 0; pos + 32u <= chunk; pos += 32u) {
                const uint8_t *e = io + pos;
                uint8_t etype = e[0];
                if (etype == 0x00u) return 0;
                if (etype == 0x85u) {
                    rem_sec = e[1];
                    seen_c0 = 0;
                    nlen = 0u;
                    fname[0] = '\0';
                    continue;
                }
                if (rem_sec > 0u) {
                    rem_sec--;
                    if (etype == 0xC0u) {
                        seen_c0 = 1;
                    } else if (etype == 0xC1u) {
                        for (uint32_t j = 0; j < 15u && nlen < 63u; j++) {
                            uint16_t ch = rd16_le(e + 2u + j * 2u);
                            if (ch == 0u) break;
                            fname[nlen++] = (ch < 128u) ? (char)ch : '?';
                        }
                        fname[nlen] = '\0';
                    }
                    if (rem_sec == 0u && seen_c0) {
                        seen_c0 = 0;
                        if (is_kill_name(fname)) return 1;
                    }
                }
            }
        }
        if (max_bytes < clus_bytes) return -1;
        cl = exfat_next_clus(fd, fat_off, clus_cnt, cl);
    }
    return cl == 0u ? 0 : -1;
}

static void fat_extract_lfn(const uint8_t *e, char *out13) {
    static const uint8_t offs[13] = {1, 3, 5, 7, 9, 14, 16, 18, 20, 22, 24, 28, 30};
    for (int i = 0; i < 13; i++) {
        uint16_t ch = rd16_le(e + offs[i]);
        if (ch == 0x0000u || ch == 0xffffu) out13[i] = '\0';
        else out13[i] = (ch < 128u) ? (char)ch : '?';
    }
}

static void fat_build_83(const uint8_t *e, char *out) {
    int k = 0, last_n = 7, last_e = 10;
    while (last_n >= 0 && e[last_n] == ' ') last_n--;
    for (int i = 0; i <= last_n; i++) out[k++] = (char)e[i];
    while (last_e >= 8 && e[last_e] == ' ') last_e--;
    if (last_e >= 8) {
        out[k++] = '.';
        for (int i = 8; i <= last_e; i++) out[k++] = (char)e[i];
    }
    out[k] = '\0';
}

/* Returns: 1 = kill file found, -1 = end-of-dir, 0 = continue */
static int fat_scan_entries(const uint8_t *io, uint32_t chunk, char lfn[66], int *lfn_valid) {
    for (uint32_t pos = 0; pos + 32u <= chunk; pos += 32u) {
        const uint8_t *e = io + pos;
        if (e[0] == 0x00u) return -1;
        if (e[0] == 0xe5u) { *lfn_valid = 0; continue; }
        uint8_t attr = e[11];
        if (attr == 0x0fu) {
            uint8_t ord = e[0] & 0x1fu;
            if (e[0] & 0x40u) {
                memset(lfn, 0, 66);
                *lfn_valid = 1;
            }
            if (*lfn_valid && ord >= 1u && ord <= 5u) {
                fat_extract_lfn(e, lfn + (ord - 1u) * 13u);
            }
            continue;
        }
        if (attr & 0x08u) { *lfn_valid = 0; continue; }
        char sname[16];
        fat_build_83(e, sname);
        const char *nm = (*lfn_valid && lfn[0]) ? lfn : sname;
        *lfn_valid = 0;
        if (is_kill_name(nm) || is_kill_name(sname)) return 1;
    }
    return 0;
}

static uint32_t fat32_next_clus(int fd, uint64_t fat_off, uint32_t cur) {
    uint8_t b4[4];
    if (!raw_read_exact(fd, fat_off + (uint64_t)cur * 4ULL, b4, 4u)) return UINT32_MAX;
    uint32_t nxt = rd32_le(b4) & 0x0fffffffu;
    if (nxt >= 0x0ffffff8u) return 0u;
    return nxt >= 2u && nxt < 0x0ffffff0u ? nxt : UINT32_MAX;
}

static int scan_fat_root_kill(int fd, uint64_t part_off, const uint8_t *vbr) {
    uint16_t bps = rd16_le(vbr + 11);
    uint8_t spc = vbr[13];
    uint16_t rsvd = rd16_le(vbr + 14);
    uint8_t nfats = vbr[16];
    uint16_t root_ent = rd16_le(vbr + 17);
    uint16_t fatsz16 = rd16_le(vbr + 22);
    uint32_t fatsz32 = rd32_le(vbr + 36);
    uint32_t root_clus = rd32_le(vbr + 44);
    if ((bps != 512u && bps != 1024u && bps != 2048u && bps != 4096u) ||
        spc == 0u || spc > 128u || (spc & (spc - 1u)) || rsvd == 0u ||
        nfats == 0u || nfats > 4u) return -1;

    uint8_t io[4096];
    char lfn[66];
    int lfn_valid = 0;

    if (fatsz16 == 0u && fatsz32 != 0u && root_clus >= 2u) {
        /* FAT32 */
        uint64_t fat_off = part_off + (uint64_t)rsvd * (uint64_t)bps;
        uint64_t data_off = fat_off + (uint64_t)nfats * (uint64_t)fatsz32 * (uint64_t)bps;
        uint32_t clus_bytes = (uint32_t)bps * (uint32_t)spc;
        uint32_t cl = root_clus;
        for (uint32_t ci = 0; ci < 16u && cl >= 2u && cl < 0x0ffffff0u; ci++) {
            uint64_t cl_off = data_off + (uint64_t)(cl - 2u) * (uint64_t)clus_bytes;
            uint32_t max_bytes = clus_bytes > 65536u ? 65536u : clus_bytes;
            for (uint32_t off = 0; off < max_bytes; off += 4096u) {
                uint32_t chunk = max_bytes - off;
                if (chunk > 4096u) chunk = 4096u;
                if (!raw_read_exact(fd, cl_off + off, io, chunk)) return -1;
                int rc = fat_scan_entries(io, chunk, lfn, &lfn_valid);
                if (rc != 0) return rc > 0 ? 1 : 0;
            }
            if (max_bytes < clus_bytes) return -1;
            cl = fat32_next_clus(fd, fat_off, cl);
        }
        return cl == 0u ? 0 : -1;
    } else if (fatsz16 != 0u && root_ent != 0u) {
        /* FAT16 / FAT12 fixed root directory */
        uint64_t root_off = part_off + ((uint64_t)rsvd + (uint64_t)nfats * (uint64_t)fatsz16) * (uint64_t)bps;
        uint32_t root_bytes = (uint32_t)root_ent * 32u;
        if (root_bytes > 65536u) root_bytes = 65536u;
        for (uint32_t off = 0; off < root_bytes; off += 4096u) {
            uint32_t chunk = root_bytes - off;
            if (chunk > 4096u) chunk = 4096u;
            if (!raw_read_exact(fd, root_off + off, io, chunk)) return -1;
            int rc = fat_scan_entries(io, chunk, lfn, &lfn_valid);
            if (rc != 0) return rc > 0 ? 1 : 0;
        }
        return (uint32_t)root_ent * 32u <= 65536u ? 0 : -1;
    }
    return -1;
}

static int probe_part_kill(int fd, uint64_t part_off) {
    uint8_t vbr[512];
    if (!raw_read_exact(fd, part_off, vbr, 512u)) return -1;
    if (memcmp(vbr + 3, "EXFAT   ", 8) == 0) {
        return scan_exfat_root_kill(fd, part_off, vbr);
    }
    if (memcmp(vbr + 82, "FAT32   ", 8) == 0 ||
        memcmp(vbr + 54, "FAT16   ", 8) == 0 ||
        memcmp(vbr + 54, "FAT12   ", 8) == 0 ||
        (vbr[510] == 0x55u && vbr[511] == 0xaau)) {
        return scan_fat_root_kill(fd, part_off, vbr);
    }
    return -1;
}

/* Returns: -1 = incomplete/invalid scan, 0 = no card, 1 = clear, 2 = kill. */
static int probe_raw_dev(const char *dev) {
    int fd = open(dev, O_RDONLY);
    if (fd < 0) return 0;
    uint8_t lba0[512];
    if (!raw_read_exact(fd, 0ULL, lba0, 512u)) {
        close(fd);
        return 0;
    }
    int is_valid = 0;
    if (memcmp(lba0 + 3, "EXFAT   ", 8) == 0) {
        int k = scan_exfat_root_kill(fd, 0ULL, lba0);
        close(fd);
        return k < 0 ? -1 : k ? 2 : 1;
    }
    if (memcmp(lba0 + 82, "FAT32   ", 8) == 0 ||
        memcmp(lba0 + 54, "FAT16   ", 8) == 0 ||
        memcmp(lba0 + 54, "FAT12   ", 8) == 0) {
        int k = scan_fat_root_kill(fd, 0ULL, lba0);
        close(fd);
        return k < 0 ? -1 : k ? 2 : 1;
    }
    if (lba0[510] == 0x55u && lba0[511] == 0xaau) {
        is_valid = -1;
        int has_gpt = 0;
        for (int p = 0; p < 4; p++) {
            if (lba0[446 + p * 16 + 4] == 0xeeu) { has_gpt = 1; break; }
        }
        if (has_gpt) {
            uint8_t gpt[512];
            if (raw_read_exact(fd, 512ULL, gpt, 512u) && memcmp(gpt, "EFI PART", 8) == 0) {
                uint64_t ent_lba = rd64_le(gpt + 72);
                uint32_t n_ent = rd32_le(gpt + 80);
                uint32_t ent_sz = rd32_le(gpt + 84);
                if (n_ent >= 1u && n_ent <= 128u && ent_sz >= 128u && ent_sz <= 512u &&
                    ent_lba >= 2u && ent_lba <= (UINT64_MAX - (uint64_t)n_ent * ent_sz) / 512ULL) {
                    for (uint32_t i = 0; i < n_ent; i++) {
                        uint8_t pe[128];
                        if (!raw_read_exact(fd, ent_lba * 512ULL + (uint64_t)i * ent_sz, pe, 128u)) {
                            close(fd);
                            return -1;
                        }
                        int used = 0;
                        for (uint32_t j = 0; j < 16u; j++) used |= pe[j];
                        if (!used) continue;
                        uint64_t first_lba = rd64_le(pe + 32);
                        if (first_lba == 0ULL || first_lba > UINT64_MAX / 512ULL) {
                            close(fd);
                            return -1;
                        }
                        int result = probe_part_kill(fd, first_lba * 512ULL);
                        if (result != 0) { close(fd); return result < 0 ? -1 : 2; }
                        is_valid = 1;
                    }
                }
            }
        } else {
            int any_part = 0;
            for (int p = 0; p < 4; p++) {
                const uint8_t *pe = lba0 + 446 + p * 16;
                uint8_t ptype = pe[4];
                uint32_t lba = rd32_le(pe + 8);
                if (ptype != 0u && lba > 0u) {
                    any_part = 1;
                    int result = probe_part_kill(fd, (uint64_t)lba * 512ULL);
                    if (result != 0) { close(fd); return result < 0 ? -1 : 2; }
                    is_valid = 1;
                }
            }
            if (!any_part) {
                int result = scan_fat_root_kill(fd, 0ULL, lba0);
                close(fd);
                return result < 0 ? -1 : result ? 2 : 1;
            }
        }
    }
    close(fd);
    return is_valid;
}

static int probe_vfs_dir_kill(const char *path) {
    DIR *d = opendir(path);
    if (!d) return 0;
    struct dirent *de;
    int saw_any = 0;
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] == '.' && (de->d_name[1] == '\0' || (de->d_name[1] == '.' && de->d_name[2] == '\0')))
            continue;
        saw_any = 1;
        if (is_kill_name(de->d_name)) {
            closedir(d);
            return 2;
        }
    }
    closedir(d);
    return saw_any ? 1 : 0;
}

static int run_sd_guard(const char *explicit_dev) {
    if (explicit_dev && explicit_dev[0]) {
        int r = probe_raw_dev(explicit_dev);
        if (r == 2) { write_str("SD_GUARD_KILL\n"); return 10; }
        if (r == 1) { write_str("SD_GUARD_OK\n"); return 0; }
        if (r < 0) { write_str("SD_GUARD_ERROR\n"); return 12; }
        write_str("SD_GUARD_NO_CARD\n");
        return 11;
    }

    static const char *const vfs_dirs[] = { "/mnt/mmca1", "/media/mmca1" };
    static const char *const raw_devs[] = {
        "/tmp_bt/sd_test.img",
        "/dev/mmca1",
        "/dev/mmca",
        "/dev/mmcblk0p1",
        "/dev/mmcblk0",
    };

    for (int attempt = 0; attempt < 5; attempt++) {
        int saw_card = 0;
        for (size_t i = 0; i < sizeof(vfs_dirs) / sizeof(vfs_dirs[0]); i++) {
            int r = probe_vfs_dir_kill(vfs_dirs[i]);
            if (r == 2) { write_str("SD_GUARD_KILL\n"); return 10; }
        }
        for (size_t i = 0; i < sizeof(raw_devs) / sizeof(raw_devs[0]); i++) {
            int r = probe_raw_dev(raw_devs[i]);
            if (r == 2) { write_str("SD_GUARD_KILL\n"); return 10; }
            if (r < 0) { write_str("SD_GUARD_ERROR\n"); return 12; }
            if (r == 1) saw_card = 1;
        }
        if (saw_card) {
            write_str("SD_GUARD_OK\n");
            return 0;
        }
        if (attempt < 4) {
            struct timespec ts;
            ts.tv_sec = 0;
            ts.tv_nsec = 200000000L; /* 200 ms */
            nanosleep(&ts, NULL);
        }
    }
    write_str("SD_GUARD_NO_CARD\n");
    return 11;
}

int main(int argc, char **argv) {
    if (argc >= 2 && strcmp(argv[1], "--sd-guard") == 0) {
        return run_sd_guard(argc >= 3 ? argv[2] : NULL);
    }
    const char *path = (argc > 1 && argv[1][0]) ? argv[1] : "/tmp";
    struct statvfs st;
    if (statvfs(path, &st) != 0) return 1;
    uint64_t bsz = st.f_frsize ? (uint64_t)st.f_frsize : (uint64_t)st.f_bsize;
    uint64_t free_kb = ((uint64_t)st.f_bavail * bsz) / 1024u;
    write_u64(free_kb);
    return 0;
}
