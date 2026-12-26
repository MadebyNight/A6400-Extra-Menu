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
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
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
            uint32_t max_bytes = clus_bytes > 262144u ? 262144u : clus_bytes;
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

/* ---------------- Clean-Room WAV -> Sony 24 kHz 32-byte SDS ADPCM Scanner ---------------- */

#define WAV_MAX_SLOTS      5u
#define WAV_MAX_INPUT_SZ   (1024u * 1024u) /* 1 MiB max input WAV */
#define WAV_OUT_RATE       24000u
#define SDS_SAMPS_PER_FRM  31u
#define SDS_MAX_FRAMES     930u            /* 29,760 B max (~1.20 s @ 24 kHz) */
#define SDS_MIN_FRAMES     8u              /* 256 B min */
#define WAV_MAX_OUT_SAMPS  (SDS_MAX_FRAMES * SDS_SAMPS_PER_FRM)

static int has_wav_ext(const char *name) {
    size_t n = strlen(name);
    if (n < 5u || name[0] == '.') return 0;
    return ascii_ieq(name + n - 4u, ".WAV");
}

static void make_display_name(const char *raw, char out[18]) {
    size_t n = strlen(raw);
    if (n >= 4u && ascii_ieq(raw + n - 4u, ".WAV")) n -= 4u;
    size_t k = 0u;
    for (size_t i = 0u; i < n && k < 16u; i++) {
        unsigned char ch = (unsigned char)raw[i];
        if (ch < 0x20u || ch == 0x7fu || ch == '\r' || ch == '\n') continue;
        out[k++] = (char)ch;
    }
    if (k == 0u) { out[0] = 'S'; out[1] = 'D'; k = 2u; }
    out[k] = '\0';
}

static int32_t read_pcm_sample(const uint8_t *p, uint16_t bits) {
    if (bits == 8u) {
        return ((int32_t)p[0] - 128) << 8;
    } else if (bits == 16u) {
        return (int32_t)(int16_t)rd16_le(p);
    } else if (bits == 24u) {
        int32_t v = (int32_t)((uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16));
        if (v & 0x800000) v |= ~0xffffff;
        return v >> 8;
    } else if (bits == 32u) {
        int32_t v = (int32_t)rd32_le(p);
        return v >> 16;
    }
    return 0;
}

static int32_t read_mono_frame(const uint8_t *data, uint32_t frame_idx,
                               uint16_t ch, uint16_t bits, uint32_t block_align) {
    const uint8_t *f = data + (size_t)frame_idx * block_align;
    uint32_t bps = (uint32_t)bits / 8u;
    int32_t s = read_pcm_sample(f, bits);
    if (ch == 2u) {
        s = (s + read_pcm_sample(f + bps, bits)) >> 1;
    }
    return s;
}

/* Converts an in-memory RIFF/WAVE PCM buffer to Sony 24 kHz 32-byte SDS ADPCM
 * (1-byte header (mode<<4)|shift + 31 signed int8 deltas per 32-byte frame)
 * and writes it to `out_path`. Returns 1 on success, 0 on invalid/unsupported WAV. */
static int convert_wav_to_pcm_file(const uint8_t *wav, uint32_t wav_sz, const char *out_path) {
    if (!wav || wav_sz < 44u || wav_sz > WAV_MAX_INPUT_SZ) return 0;
    if (memcmp(wav, "RIFF", 4) != 0 || memcmp(wav + 8, "WAVE", 4) != 0) return 0;

    uint16_t audio_fmt = 0u, channels = 0u, bits = 0u, block_align = 0u;
    uint32_t sample_rate = 0u;
    const uint8_t *data_ptr = NULL;
    uint32_t data_sz = 0u;

    uint32_t pos = 12u;
    while (pos + 8u <= wav_sz) {
        uint32_t csz = rd32_le(wav + pos + 4u);
        uint32_t body = pos + 8u;
        if (body > wav_sz) break;
        uint32_t avail = wav_sz - body;
        uint32_t use_sz = csz > avail ? avail : csz;
        if (memcmp(wav + pos, "fmt ", 4) == 0 && use_sz >= 16u) {
            audio_fmt   = rd16_le(wav + body + 0u);
            channels    = rd16_le(wav + body + 2u);
            sample_rate = rd32_le(wav + body + 4u);
            block_align = rd16_le(wav + body + 12u);
            bits        = rd16_le(wav + body + 14u);
            if (audio_fmt == 0xfffeu && use_sz >= 40u) {
                audio_fmt = rd16_le(wav + body + 24u);
            }
        } else if (memcmp(wav + pos, "data", 4) == 0 && use_sz > 0u) {
            data_ptr = wav + body;
            data_sz = use_sz;
        }
        uint32_t step = 8u + csz + (csz & 1u);
        if (step < 8u || pos + step <= pos) break;
        pos += step;
    }

    if (audio_fmt != 1u) return 0;
    if (channels != 1u && channels != 2u) return 0;
    if (bits != 8u && bits != 16u && bits != 24u && bits != 32u) return 0;
    if (sample_rate < 8000u || sample_rate > 192000u) return 0;
    uint32_t min_align = (uint32_t)channels * ((uint32_t)bits / 8u);
    if (block_align < min_align || !data_ptr) return 0;

    uint32_t in_frames = data_sz / block_align;
    if (in_frames < 16u) return 0;

    uint64_t out_frames_64 = ((uint64_t)in_frames * (uint64_t)WAV_OUT_RATE) / (uint64_t)sample_rate;
    if (out_frames_64 < 16u) return 0;
    if (out_frames_64 > WAV_MAX_OUT_SAMPS) out_frames_64 = WAV_MAX_OUT_SAMPS;
    uint32_t out_samps = (uint32_t)out_frames_64;

    int16_t *pcm = (int16_t *)malloc((size_t)out_samps * sizeof(int16_t));
    if (!pcm) return 0;

    /* 16.16 fixed-point linear resample to 24 kHz mono signed 16-bit */
    uint64_t step_fp = ((uint64_t)sample_rate << 16) / (uint64_t)WAV_OUT_RATE;
    uint64_t pos_fp = 0ULL;
    for (uint32_t i = 0u; i < out_samps; i++) {
        uint32_t idx0 = (uint32_t)(pos_fp >> 16);
        uint32_t frac = (uint32_t)(pos_fp & 0xffffu);
        if (idx0 >= in_frames) idx0 = in_frames - 1u;
        uint32_t idx1 = (idx0 + 1u < in_frames) ? (idx0 + 1u) : idx0;
        int32_t s0 = read_mono_frame(data_ptr, idx0, channels, bits, block_align);
        int32_t s1 = read_mono_frame(data_ptr, idx1, channels, bits, block_align);
        int32_t s = s0 + (((s1 - s0) * (int32_t)frac) >> 16);
        if (s < -32768) s = -32768;
        if (s > 32767)  s = 32767;
        pcm[i] = (int16_t)s;
        pos_fp += step_fp;
    }

    /* Trim leading silence (keep 5 ms = 120 samples pre-roll) */
    uint32_t start = 0u;
    for (uint32_t i = 0u; i < out_samps; i++) {
        int32_t v = pcm[i];
        if (v > 150 || v < -150) {
            start = (i > 120u) ? (i - 120u) : 0u;
            break;
        }
    }
    int16_t *work = pcm + start;
    uint32_t wlen = out_samps - start;

    /* Normalize peak amplitude to 29,000 so quiet WAVs are audible without clipping */
    int32_t peak = 0;
    for (uint32_t i = 0u; i < wlen; i++) {
        int32_t a = work[i] < 0 ? -(int32_t)work[i] : (int32_t)work[i];
        if (a > peak) peak = a;
    }
    if (peak > 0) {
        for (uint32_t i = 0u; i < wlen; i++) {
            int32_t v = (int32_t)(((int64_t)work[i] * 29000LL) / (int64_t)peak);
            if (v < -32767) v = -32767;
            if (v > 32767)  v = 32767;
            work[i] = (int16_t)v;
        }
    }

    /* Trim trailing silence (keep 25 ms = 600 samples tail) */
    uint32_t active = wlen;
    for (uint32_t i = wlen; i > 0u; i--) {
        int32_t v = work[i - 1u];
        if (v > 80 || v < -80) {
            active = i + 600u;
            if (active > wlen) active = wlen;
            break;
        }
    }
    if (active > WAV_MAX_OUT_SAMPS) active = WAV_MAX_OUT_SAMPS;

    /* 10 ms (240 samples) linear fade-out to prevent end-of-clip click */
    uint32_t fade = (active > 240u) ? 240u : active;
    for (uint32_t i = 0u; i < fade; i++) {
        uint32_t idx = active - fade + i;
        int32_t num = (int32_t)(fade - 1u - i);
        work[idx] = (int16_t)(((int32_t)work[idx] * num) / (int32_t)fade);
    }

    /* Compute Sony SDS ADPCM frame count (31 samples -> 32 bytes per frame) */
    uint32_t nframes = (active + SDS_SAMPS_PER_FRM - 1u) / SDS_SAMPS_PER_FRM + 1u;
    if (nframes < SDS_MIN_FRAMES) nframes = SDS_MIN_FRAMES;
    if (nframes > SDS_MAX_FRAMES) nframes = SDS_MAX_FRAMES;

    int fd = open(out_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) { free(pcm); return 0; }

    uint8_t obuf[512]; /* 16 SDS frames * 32 bytes */
    uint32_t ob_used = 0u;
    int32_t prev = 0;
    int ok = 1;

    for (uint32_t f = 0u; f < nframes; f++) {
        int16_t chunk[SDS_SAMPS_PER_FRM];
        int all_zero = (prev == 0);
        for (uint32_t j = 0u; j < SDS_SAMPS_PER_FRM; j++) {
            uint32_t si = f * SDS_SAMPS_PER_FRM + j;
            int16_t s = (si < active) ? work[si] : 0;
            chunk[j] = s;
            if (s != 0) all_zero = 0;
        }

        uint8_t best_frm[32];
        if (all_zero) {
            memset(best_frm, 0, 32u);
        } else {
            uint64_t best_err = ~0ULL;
            int32_t best_prev = prev;
            for (int mode = 0; mode <= 1; mode++) {
                for (int sh = 0; sh <= 8; sh++) {
                    int32_t p = prev;
                    uint64_t err = 0ULL;
                    uint8_t cand[32];
                    cand[0] = (uint8_t)((mode << 4) | sh);
                    int32_t half = (sh > 0) ? (1 << (sh - 1)) : 0;
                    for (uint32_t j = 0u; j < SDS_SAMPS_PER_FRM; j++) {
                        int32_t target = (int32_t)chunk[j];
                        int32_t pred = (mode == 0) ? 0 : ((p * 15) / 16);
                        int32_t diff = target - pred;
                        int32_t q = (diff >= 0) ? ((diff + half) >> sh) : -((-diff + half) >> sh);
                        if (q < -128) q = -128;
                        if (q > 127)  q = 127;
                        int32_t rec = pred + (q << sh);
                        if (rec < -32768) rec = -32768;
                        if (rec > 32767)  rec = 32767;
                        int32_t d = target - rec;
                        err += (uint64_t)((int64_t)d * (int64_t)d);
                        cand[1u + j] = (uint8_t)(int8_t)q;
                        p = rec;
                    }
                    if (err < best_err) {
                        best_err = err;
                        best_prev = p;
                        memcpy(best_frm, cand, 32u);
                    }
                }
            }
            prev = best_prev;
        }

        memcpy(obuf + ob_used, best_frm, 32u);
        ob_used += 32u;
        if (ob_used == sizeof(obuf)) {
            if (write(fd, obuf, sizeof(obuf)) != (ssize_t)sizeof(obuf)) { ok = 0; break; }
            ob_used = 0u;
        }
    }
    if (ok && ob_used > 0u) {
        if (write(fd, obuf, ob_used) != (ssize_t)ob_used) ok = 0;
    }
    close(fd);
    free(pcm);
    if (!ok) unlink(out_path);
    return ok;
}

typedef struct {
    const char *out_dir;
    uint32_t    count;
    char        names[WAV_MAX_SLOTS][18];
} WavScanCtx;

static void build_slot_path(const char *dir, uint32_t slot, char *out, size_t cap) {
    size_t dlen = strlen(dir);
    if (dlen + 24u >= cap) { out[0] = '\0'; return; }
    memcpy(out, dir, dlen);
    const char *sfx = "/sd_snd_0.pcm";
    size_t slen = strlen(sfx);
    memcpy(out + dlen, sfx, slen + 1u);
    out[dlen + 8u] = (char)('0' + (slot % 10u));
}

static void wav_try_add(WavScanCtx *sc, const char *raw_name, const uint8_t *wav, uint32_t sz) {
    if (sc->count >= WAV_MAX_SLOTS) return;
    char dst[160];
    build_slot_path(sc->out_dir, sc->count, dst, sizeof(dst));
    if (!dst[0]) return;
    if (convert_wav_to_pcm_file(wav, sz, dst)) {
        make_display_name(raw_name, sc->names[sc->count]);
        sc->count++;
    }
}

/* Read an exFAT file into malloc buffer (supports contiguous flag and FAT chain). */
static uint8_t *exfat_read_file(int fd, uint64_t fat_off, uint64_t heap_off,
                                uint32_t clus_shift, uint32_t clus_cnt,
                                uint32_t first_cl, uint64_t file_sz, int no_fat_chain) {
    if (file_sz < 44ULL || file_sz > WAV_MAX_INPUT_SZ || first_cl < 2u) return NULL;
    uint32_t sz = (uint32_t)file_sz;
    uint8_t *buf = (uint8_t *)malloc(sz);
    if (!buf) return NULL;
    uint32_t clus_bytes = 1u << clus_shift;
    uint32_t cl = first_cl;
    uint32_t done = 0u;
    for (uint32_t guard = 0u; done < sz && guard < 4096u && cl >= 2u && cl < clus_cnt + 2u; guard++) {
        uint64_t off = heap_off + ((uint64_t)(cl - 2u) << clus_shift);
        uint32_t take = sz - done;
        if (take > clus_bytes) take = clus_bytes;
        if (!raw_read_exact(fd, off, buf + done, take)) { free(buf); return NULL; }
        done += take;
        if (done < sz) cl = no_fat_chain ? (cl + 1u) : exfat_next_clus(fd, fat_off, clus_cnt, cl);
    }
    if (done < sz) { free(buf); return NULL; }
    return buf;
}

static void scan_exfat_sounds(int fd, uint64_t part_off, const uint8_t *vbr, WavScanCtx *sc) {
    uint8_t sec_sh = vbr[108], spc_sh = vbr[109];
    if (sec_sh < 9u || sec_sh > 12u || (uint32_t)sec_sh + spc_sh > 25u) return;
    uint32_t clus_shift = (uint32_t)sec_sh + (uint32_t)spc_sh;
    uint32_t clus_bytes = 1u << clus_shift;
    uint64_t fat_off  = part_off + ((uint64_t)rd32_le(vbr + 80) << sec_sh);
    uint64_t heap_off = part_off + ((uint64_t)rd32_le(vbr + 88) << sec_sh);
    uint32_t clus_cnt = rd32_le(vbr + 92);
    uint32_t root_cl  = rd32_le(vbr + 96);
    if (root_cl < 2u || clus_cnt == 0u) return;

    /* Pass 1: find /SOUNDS directory cluster; Pass 2: scan WAV files inside it */
    uint32_t dir_cl = 0u;
    int dir_nofat = 0;
    uint8_t io[4096];

    for (int pass = 0; pass < 2; pass++) {
        uint32_t cl = (pass == 0) ? root_cl : dir_cl;
        int nofat_dir = (pass == 0) ? 0 : dir_nofat;
        if (cl < 2u) return;
        uint32_t rem_sec = 0u, nlen = 0u;
        uint16_t cur_attr = 0u;
        uint32_t cur_cl = 0u;
        uint64_t cur_sz = 0ULL;
        int seen_c0 = 0, cur_nofat = 0;
        char fname[64];
        fname[0] = '\0';

        for (uint32_t ci = 0u; ci < 16u && cl >= 2u && cl < clus_cnt + 2u; ci++) {
            uint64_t cl_off = heap_off + ((uint64_t)(cl - 2u) << clus_shift);
            uint32_t max_bytes = clus_bytes > 262144u ? 262144u : clus_bytes;
            for (uint32_t off = 0u; off < max_bytes; off += 4096u) {
                uint32_t chunk = max_bytes - off;
                if (chunk > 4096u) chunk = 4096u;
                if (!raw_read_exact(fd, cl_off + off, io, chunk)) return;
                for (uint32_t pos = 0u; pos + 32u <= chunk; pos += 32u) {
                    const uint8_t *e = io + pos;
                    uint8_t etype = e[0];
                    if (etype == 0x00u) goto pass_done;
                    if (etype == 0x85u) {
                        rem_sec = e[1];
                        cur_attr = rd16_le(e + 4u);
                        seen_c0 = 0; cur_cl = 0u; cur_sz = 0ULL; cur_nofat = 0;
                        nlen = 0u; fname[0] = '\0';
                        continue;
                    }
                    if (rem_sec > 0u) {
                        rem_sec--;
                        if (etype == 0xC0u) {
                            seen_c0 = 1;
                            cur_nofat = (e[1] & 2u) != 0u;
                            cur_cl = rd32_le(e + 20u);
                            cur_sz = rd64_le(e + 24u);
                        } else if (etype == 0xC1u) {
                            for (uint32_t j = 0u; j < 15u && nlen < 63u; j++) {
                                uint16_t ch = rd16_le(e + 2u + j * 2u);
                                if (ch == 0u) break;
                                fname[nlen++] = (ch < 128u) ? (char)ch : '?';
                            }
                            fname[nlen] = '\0';
                        }
                        if (rem_sec == 0u && seen_c0) {
                            seen_c0 = 0;
                            if (pass == 0) {
                                if ((cur_attr & 0x10u) && ascii_ieq(fname, "SOUNDS")) {
                                    dir_cl = cur_cl;
                                    dir_nofat = cur_nofat;
                                    goto pass_done;
                                }
                            } else {
                                if (!(cur_attr & 0x10u) && has_wav_ext(fname)) {
                                    uint8_t *w = exfat_read_file(fd, fat_off, heap_off, clus_shift,
                                                                 clus_cnt, cur_cl, cur_sz, cur_nofat);
                                    if (w) {
                                        wav_try_add(sc, fname, w, (uint32_t)cur_sz);
                                        free(w);
                                    }
                                    if (sc->count >= WAV_MAX_SLOTS) return;
                                }
                            }
                        }
                    }
                }
            }
            cl = nofat_dir ? (cl + 1u) : exfat_next_clus(fd, fat_off, clus_cnt, cl);
        }
pass_done:
        if (pass == 0 && dir_cl < 2u) return;
    }
}

static uint32_t fat16_next_clus(int fd, uint64_t fat_off, uint32_t cur) {
    uint8_t b2[2];
    if (!raw_read_exact(fd, fat_off + (uint64_t)cur * 2ULL, b2, 2u)) return 0u;
    uint32_t nxt = rd16_le(b2);
    return (nxt >= 2u && nxt < 0xfff8u) ? nxt : 0u;
}

static uint8_t *fat_read_file(int fd, uint64_t fat_off, uint64_t data_off,
                              uint32_t clus_bytes, int is_fat32,
                              uint32_t first_cl, uint32_t file_sz) {
    if (file_sz < 44u || file_sz > WAV_MAX_INPUT_SZ || first_cl < 2u) return NULL;
    uint8_t *buf = (uint8_t *)malloc(file_sz);
    if (!buf) return NULL;
    uint32_t cl = first_cl, done = 0u;
    for (uint32_t guard = 0u; done < file_sz && guard < 4096u && cl >= 2u; guard++) {
        uint64_t off = data_off + (uint64_t)(cl - 2u) * (uint64_t)clus_bytes;
        uint32_t take = file_sz - done;
        if (take > clus_bytes) take = clus_bytes;
        if (!raw_read_exact(fd, off, buf + done, take)) { free(buf); return NULL; }
        done += take;
        if (done < file_sz) cl = is_fat32 ? fat32_next_clus(fd, fat_off, cl) : fat16_next_clus(fd, fat_off, cl);
    }
    if (done < file_sz) { free(buf); return NULL; }
    return buf;
}

static void scan_fat_sounds(int fd, uint64_t part_off, const uint8_t *vbr, WavScanCtx *sc) {
    uint16_t bps = rd16_le(vbr + 11);
    uint8_t spc = vbr[13];
    uint16_t rsvd = rd16_le(vbr + 14);
    uint8_t nfats = vbr[16];
    uint16_t root_ent = rd16_le(vbr + 17);
    uint16_t fatsz16 = rd16_le(vbr + 22);
    uint32_t fatsz32 = rd32_le(vbr + 36);
    uint32_t root_clus = rd32_le(vbr + 44);
    if ((bps != 512u && bps != 1024u && bps != 2048u && bps != 4096u) ||
        spc == 0u || spc > 128u || nfats == 0u || nfats > 4u) return;

    int is_fat32 = (fatsz16 == 0u && fatsz32 != 0u && root_clus >= 2u);
    uint64_t fat_off = part_off + (uint64_t)rsvd * (uint64_t)bps;
    uint32_t clus_bytes = (uint32_t)bps * (uint32_t)spc;
    uint64_t data_off = is_fat32
        ? (fat_off + (uint64_t)nfats * (uint64_t)fatsz32 * (uint64_t)bps)
        : (fat_off + (uint64_t)nfats * (uint64_t)fatsz16 * (uint64_t)bps + (uint64_t)root_ent * 32ULL);

    uint8_t io[4096];
    char lfn[66];
    int lfn_valid = 0;
    uint32_t sounds_cl = 0u;

    /* Find /SOUNDS directory */
    if (is_fat32) {
        uint32_t cl = root_clus;
        for (uint32_t ci = 0u; ci < 16u && cl >= 2u && !sounds_cl; ci++) {
            uint64_t cl_off = data_off + (uint64_t)(cl - 2u) * (uint64_t)clus_bytes;
            uint32_t max_b = clus_bytes > 262144u ? 262144u : clus_bytes;
            for (uint32_t off = 0u; off < max_b && !sounds_cl; off += 4096u) {
                uint32_t chunk = (max_b - off > 4096u) ? 4096u : (max_b - off);
                if (!raw_read_exact(fd, cl_off + off, io, chunk)) return;
                for (uint32_t pos = 0u; pos + 32u <= chunk; pos += 32u) {
                    const uint8_t *e = io + pos;
                    if (e[0] == 0x00u) goto found_check;
                    if (e[0] == 0xe5u) { lfn_valid = 0; continue; }
                    if (e[11] == 0x0fu) {
                        uint8_t ord = e[0] & 0x1fu;
                        if (e[0] & 0x40u) { memset(lfn, 0, 66); lfn_valid = 1; }
                        if (lfn_valid && ord >= 1u && ord <= 5u) fat_extract_lfn(e, lfn + (ord - 1u) * 13u);
                        continue;
                    }
                    char sname[16]; fat_build_83(e, sname);
                    const char *nm = (lfn_valid && lfn[0]) ? lfn : sname;
                    lfn_valid = 0;
                    if ((e[11] & 0x10u) && (ascii_ieq(nm, "SOUNDS") || ascii_ieq(sname, "SOUNDS"))) {
                        sounds_cl = ((uint32_t)rd16_le(e + 20u) << 16) | (uint32_t)rd16_le(e + 26u);
                        break;
                    }
                }
            }
            cl = fat32_next_clus(fd, fat_off, cl);
        }
    } else if (fatsz16 != 0u && root_ent != 0u) {
        uint64_t root_off = fat_off + (uint64_t)nfats * (uint64_t)fatsz16 * (uint64_t)bps;
        uint32_t root_bytes = (uint32_t)root_ent * 32u;
        if (root_bytes > 65536u) root_bytes = 65536u;
        for (uint32_t off = 0u; off < root_bytes && !sounds_cl; off += 4096u) {
            uint32_t chunk = (root_bytes - off > 4096u) ? 4096u : (root_bytes - off);
            if (!raw_read_exact(fd, root_off + off, io, chunk)) return;
            for (uint32_t pos = 0u; pos + 32u <= chunk; pos += 32u) {
                const uint8_t *e = io + pos;
                if (e[0] == 0x00u) goto found_check;
                if (e[0] == 0xe5u) { lfn_valid = 0; continue; }
                if (e[11] == 0x0fu) {
                    uint8_t ord = e[0] & 0x1fu;
                    if (e[0] & 0x40u) { memset(lfn, 0, 66); lfn_valid = 1; }
                    if (lfn_valid && ord >= 1u && ord <= 5u) fat_extract_lfn(e, lfn + (ord - 1u) * 13u);
                    continue;
                }
                char sname[16]; fat_build_83(e, sname);
                const char *nm = (lfn_valid && lfn[0]) ? lfn : sname;
                lfn_valid = 0;
                if ((e[11] & 0x10u) && (ascii_ieq(nm, "SOUNDS") || ascii_ieq(sname, "SOUNDS"))) {
                    sounds_cl = (uint32_t)rd16_le(e + 26u);
                    break;
                }
            }
        }
    }

found_check:
    if (sounds_cl < 2u) return;
    lfn_valid = 0;
    uint32_t cl = sounds_cl;
    for (uint32_t ci = 0u; ci < 16u && cl >= 2u; ci++) {
        uint64_t cl_off = data_off + (uint64_t)(cl - 2u) * (uint64_t)clus_bytes;
        uint32_t max_b = clus_bytes > 65536u ? 65536u : clus_bytes;
        for (uint32_t off = 0u; off < max_b; off += 4096u) {
            uint32_t chunk = (max_b - off > 4096u) ? 4096u : (max_b - off);
            if (!raw_read_exact(fd, cl_off + off, io, chunk)) return;
            for (uint32_t pos = 0u; pos + 32u <= chunk; pos += 32u) {
                const uint8_t *e = io + pos;
                if (e[0] == 0x00u) return;
                if (e[0] == 0xe5u) { lfn_valid = 0; continue; }
                if (e[11] == 0x0fu) {
                    uint8_t ord = e[0] & 0x1fu;
                    if (e[0] & 0x40u) { memset(lfn, 0, 66); lfn_valid = 1; }
                    if (lfn_valid && ord >= 1u && ord <= 5u) fat_extract_lfn(e, lfn + (ord - 1u) * 13u);
                    continue;
                }
                if (e[11] & 0x18u) { lfn_valid = 0; continue; } /* skip volume/dir */
                char sname[16]; fat_build_83(e, sname);
                const char *nm = (lfn_valid && lfn[0]) ? lfn : sname;
                lfn_valid = 0;
                if (has_wav_ext(nm)) {
                    uint32_t fcl = is_fat32
                        ? (((uint32_t)rd16_le(e + 20u) << 16) | (uint32_t)rd16_le(e + 26u))
                        : (uint32_t)rd16_le(e + 26u);
                    uint32_t fsz = rd32_le(e + 28u);
                    uint8_t *w = fat_read_file(fd, fat_off, data_off, clus_bytes, is_fat32, fcl, fsz);
                    if (w) {
                        wav_try_add(sc, nm, w, fsz);
                        free(w);
                    }
                    if (sc->count >= WAV_MAX_SLOTS) return;
                }
            }
        }
        cl = is_fat32 ? fat32_next_clus(fd, fat_off, cl) : fat16_next_clus(fd, fat_off, cl);
    }
}

static void scan_part_sounds(int fd, uint64_t part_off, WavScanCtx *sc) {
    uint8_t vbr[512];
    if (!raw_read_exact(fd, part_off, vbr, 512u)) return;
    if (memcmp(vbr + 3, "EXFAT   ", 8) == 0) {
        scan_exfat_sounds(fd, part_off, vbr, sc);
    } else if (memcmp(vbr + 82, "FAT32   ", 8) == 0 ||
               memcmp(vbr + 54, "FAT16   ", 8) == 0 ||
               memcmp(vbr + 54, "FAT12   ", 8) == 0 ||
               (vbr[510] == 0x55u && vbr[511] == 0xaau)) {
        scan_fat_sounds(fd, part_off, vbr, sc);
    }
}

static void scan_raw_dev_sounds(const char *dev, WavScanCtx *sc) {
    int fd = open(dev, O_RDONLY);
    if (fd < 0) return;
    uint8_t lba0[512];
    if (!raw_read_exact(fd, 0ULL, lba0, 512u)) { close(fd); return; }
    if (memcmp(lba0 + 3, "EXFAT   ", 8) == 0) {
        scan_exfat_sounds(fd, 0ULL, lba0, sc);
    } else if (memcmp(lba0 + 82, "FAT32   ", 8) == 0 ||
               memcmp(lba0 + 54, "FAT16   ", 8) == 0 ||
               memcmp(lba0 + 54, "FAT12   ", 8) == 0) {
        scan_fat_sounds(fd, 0ULL, lba0, sc);
    } else if (lba0[510] == 0x55u && lba0[511] == 0xaau) {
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
                if (n_ent > 8u) n_ent = 8u;
                if (ent_sz >= 128u && ent_sz <= 512u) {
                    for (uint32_t i = 0u; i < n_ent && sc->count < WAV_MAX_SLOTS; i++) {
                        uint8_t pe[128];
                        if (!raw_read_exact(fd, ent_lba * 512ULL + (uint64_t)i * ent_sz, pe, 128u)) break;
                        uint64_t first_lba = rd64_le(pe + 32);
                        if (first_lba > 0ULL) scan_part_sounds(fd, first_lba * 512ULL, sc);
                    }
                }
            }
        } else {
            int any_part = 0;
            for (int p = 0; p < 4 && sc->count < WAV_MAX_SLOTS; p++) {
                const uint8_t *pe = lba0 + 446 + p * 16;
                uint32_t lba = rd32_le(pe + 8);
                if (pe[4] != 0u && lba > 0u) {
                    any_part = 1;
                    scan_part_sounds(fd, (uint64_t)lba * 512ULL, sc);
                }
            }
            if (!any_part) scan_fat_sounds(fd, 0ULL, lba0, sc);
        }
    }
    close(fd);
}

static void scan_vfs_sounds_dir(const char *sdir, WavScanCtx *sc) {
    DIR *d = opendir(sdir);
    if (!d) return;
    struct dirent *de;
    while ((de = readdir(d)) != NULL && sc->count < WAV_MAX_SLOTS) {
        if (!has_wav_ext(de->d_name)) continue;
        char full[256];
        size_t dl = strlen(sdir), nl = strlen(de->d_name);
        if (dl + 1u + nl + 1u >= sizeof(full)) continue;
        memcpy(full, sdir, dl);
        full[dl] = '/';
        memcpy(full + dl + 1u, de->d_name, nl + 1u);
        int fd = open(full, O_RDONLY);
        if (fd < 0) continue;
        off_t fsz = lseek(fd, 0, SEEK_END);
        if (fsz >= 44 && fsz <= (off_t)WAV_MAX_INPUT_SZ) {
            lseek(fd, 0, SEEK_SET);
            uint8_t *buf = (uint8_t *)malloc((size_t)fsz);
            if (buf) {
                ssize_t got = 0;
                while (got < fsz) {
                    ssize_t r = read(fd, buf + got, (size_t)(fsz - got));
                    if (r <= 0) break;
                    got += r;
                }
                if (got == fsz) wav_try_add(sc, de->d_name, buf, (uint32_t)fsz);
                free(buf);
            }
        }
        close(fd);
    }
    closedir(d);
}

static int run_scan_wav(const char *out_dir, const char *explicit_src) {
    WavScanCtx sc;
    memset(&sc, 0, sizeof(sc));
    sc.out_dir = out_dir;

    if (explicit_src && explicit_src[0]) {
        DIR *d = opendir(explicit_src);
        if (d) {
            closedir(d);
            scan_vfs_sounds_dir(explicit_src, &sc);
        } else {
            scan_raw_dev_sounds(explicit_src, &sc);
        }
    } else {
        static const char *const vfs_sdirs[] = {
            "/mnt/mmca1/SOUNDS", "/mnt/mmca1/sounds",
            "/media/mmca1/SOUNDS", "/media/mmca1/sounds",
        };
        static const char *const raw_devs[] = {
            "/tmp_bt/sd_test.img",
            "/dev/mmca1", "/dev/mmca",
            "/dev/mmcblk0p1", "/dev/mmcblk0",
        };
        for (size_t i = 0; i < sizeof(vfs_sdirs) / sizeof(vfs_sdirs[0]) && sc.count == 0u; i++) {
            scan_vfs_sounds_dir(vfs_sdirs[i], &sc);
        }
        for (size_t i = 0; i < sizeof(raw_devs) / sizeof(raw_devs[0]) && sc.count == 0u; i++) {
            scan_raw_dev_sounds(raw_devs[i], &sc);
        }
    }

    char npath[160];
    size_t dl = strlen(out_dir);
    if (dl + 24u < sizeof(npath)) {
        memcpy(npath, out_dir, dl);
        memcpy(npath + dl, "/sd_snd_names.txt", 18u);
        int fd = open(npath, O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (fd >= 0) {
            for (uint32_t i = 0u; i < sc.count; i++) {
                (void)write(fd, sc.names[i], strlen(sc.names[i]));
                (void)write(fd, "\n", 1u);
            }
            close(fd);
        }
    }
    write_str("SD_WAV_COUNT=");
    write_u64(sc.count);
    return 0;
}

/* ---------------- Fast 15ms Read-Only Raw SD /DCIM Newest JPG Scanner (--newest-dcim) ---------------- */

typedef struct {
    char best_dir[16];
    char best_file[16];
} DcimScanCtx;

static int is_dcim_subdir(const char *s) {
    return strlen(s) == 8u && s[0] >= '1' && s[0] <= '9' &&
           s[1] >= '0' && s[1] <= '9' && s[2] >= '0' && s[2] <= '9';
}

static int is_dcim_jpg(const char *s) {
    if (strlen(s) != 12u) return 0;
    return ascii_ieq(s + 8, ".JPG");
}

static void str_upper_copy(char *dst, const char *src, size_t n) {
    for (size_t i = 0; i < n; i++) dst[i] = ascii_up(src[i]);
    dst[n] = '\0';
}

static void scan_exfat_dcim(int fd, uint64_t part_off, const uint8_t *vbr, DcimScanCtx *ctx) {
    uint8_t sec_sh = vbr[108], spc_sh = vbr[109];
    if (sec_sh < 9u || sec_sh > 12u || (uint32_t)sec_sh + spc_sh > 25u) return;
    uint32_t clus_shift = (uint32_t)sec_sh + spc_sh;
    uint32_t clus_bytes = 1u << clus_shift;
    uint64_t fat_off  = part_off + ((uint64_t)rd32_le(vbr + 80) << sec_sh);
    uint64_t heap_off = part_off + ((uint64_t)rd32_le(vbr + 88) << sec_sh);
    uint32_t clus_cnt = rd32_le(vbr + 92);
    uint32_t root_cl  = rd32_le(vbr + 96);
    if (root_cl < 2u || clus_cnt == 0u) return;

    uint32_t dcim_cl = 0u, sub_cl = 0u;
    int dcim_nf = 0, sub_nf = 0;
    uint8_t io[4096];

    /* Pass 0: find /DCIM; Pass 1: find highest xxxMSDCF in /DCIM; Pass 2: find highest *.JPG */
    for (int pass = 0; pass < 3; pass++) {
        uint32_t cl = (pass == 0) ? root_cl : ((pass == 1) ? dcim_cl : sub_cl);
        int nofat_dir = (pass == 0) ? 0 : ((pass == 1) ? dcim_nf : sub_nf);
        if (cl < 2u) return;
        uint32_t rem_sec = 0u, nlen = 0u, cur_cl = 0u;
        uint16_t cur_attr = 0u;
        int seen_c0 = 0, cur_nf = 0;
        char fname[64]; fname[0] = '\0';
        uint32_t max_ci = (pass == 2) ? 64u : 16u;

        for (uint32_t ci = 0u; ci < max_ci && cl >= 2u && cl < clus_cnt + 2u; ci++) {
            uint64_t cl_off = heap_off + ((uint64_t)(cl - 2u) << clus_shift);
            uint32_t max_b = clus_bytes > 262144u ? 262144u : clus_bytes;
            for (uint32_t off = 0u; off < max_b; off += 4096u) {
                uint32_t chunk = (max_b - off > 4096u) ? 4096u : (max_b - off);
                if (!raw_read_exact(fd, cl_off + off, io, chunk)) return;
                for (uint32_t pos = 0u; pos + 32u <= chunk; pos += 32u) {
                    const uint8_t *e = io + pos;
                    uint8_t etype = e[0];
                    if (etype == 0x00u) goto ex_pass_done;
                    if (etype == 0x85u) {
                        rem_sec = e[1]; cur_attr = rd16_le(e + 4u);
                        seen_c0 = 0; cur_cl = 0u; cur_nf = 0; nlen = 0u; fname[0] = '\0';
                        continue;
                    }
                    if (rem_sec > 0u) {
                        rem_sec--;
                        if (etype == 0xC0u) {
                            seen_c0 = 1;
                            cur_nf = (e[1] & 2u) != 0u;
                            cur_cl = rd32_le(e + 20u);
                        } else if (etype == 0xC1u) {
                            for (uint32_t j = 0u; j < 15u && nlen < 63u; j++) {
                                uint16_t ch = rd16_le(e + 2u + j * 2u);
                                if (ch == 0u) break;
                                fname[nlen++] = (ch < 128u) ? (char)ch : '?';
                            }
                            fname[nlen] = '\0';
                        }
                        if (rem_sec == 0u && seen_c0) {
                            seen_c0 = 0;
                            if (pass == 0) {
                                if ((cur_attr & 0x10u) && ascii_ieq(fname, "DCIM")) {
                                    dcim_cl = cur_cl; dcim_nf = cur_nf;
                                    goto ex_pass_done;
                                }
                            } else if (pass == 1) {
                                if ((cur_attr & 0x10u) && is_dcim_subdir(fname)) {
                                    char up[16]; str_upper_copy(up, fname, 8u);
                                    if (!ctx->best_dir[0] || strcmp(up, ctx->best_dir) > 0) {
                                        memcpy(ctx->best_dir, up, 9u);
                                        sub_cl = cur_cl; sub_nf = cur_nf;
                                    }
                                }
                            } else {
                                if (!(cur_attr & 0x10u) && is_dcim_jpg(fname)) {
                                    char up[16]; str_upper_copy(up, fname, 12u);
                                    if (!ctx->best_file[0] || strcmp(up, ctx->best_file) > 0) {
                                        memcpy(ctx->best_file, up, 13u);
                                    }
                                }
                            }
                        }
                    }
                }
            }
            cl = nofat_dir ? (cl + 1u) : exfat_next_clus(fd, fat_off, clus_cnt, cl);
        }
ex_pass_done:
        if (pass == 0 && dcim_cl < 2u) return;
        if (pass == 1 && sub_cl < 2u) return;
    }
}

static void scan_fat_dcim(int fd, uint64_t part_off, const uint8_t *vbr, DcimScanCtx *ctx) {
    uint16_t bps = rd16_le(vbr + 11);
    uint8_t spc = vbr[13];
    uint16_t rsvd = rd16_le(vbr + 14);
    uint8_t nfats = vbr[16];
    uint16_t root_ent = rd16_le(vbr + 17);
    uint16_t fatsz16 = rd16_le(vbr + 22);
    uint32_t fatsz32 = rd32_le(vbr + 36);
    uint32_t root_clus = rd32_le(vbr + 44);
    if ((bps != 512u && bps != 1024u && bps != 2048u && bps != 4096u) ||
        spc == 0u || spc > 128u || nfats == 0u || nfats > 4u) return;

    int is_fat32 = (fatsz16 == 0u && fatsz32 != 0u && root_clus >= 2u);
    uint64_t fat_off = part_off + (uint64_t)rsvd * (uint64_t)bps;
    uint32_t clus_bytes = (uint32_t)bps * (uint32_t)spc;
    uint64_t data_off = is_fat32
        ? (fat_off + (uint64_t)nfats * (uint64_t)fatsz32 * (uint64_t)bps)
        : (fat_off + (uint64_t)nfats * (uint64_t)fatsz16 * (uint64_t)bps + (uint64_t)root_ent * 32ULL);

    uint8_t io[4096];
    uint32_t dcim_cl = 0u, sub_cl = 0u;

    /* Pass 0: find /DCIM */
    if (is_fat32) {
        uint32_t cl = root_clus;
        for (uint32_t ci = 0u; ci < 16u && cl >= 2u && !dcim_cl; ci++) {
            uint64_t cl_off = data_off + (uint64_t)(cl - 2u) * (uint64_t)clus_bytes;
            uint32_t max_b = clus_bytes > 262144u ? 262144u : clus_bytes;
            for (uint32_t off = 0u; off < max_b && !dcim_cl; off += 4096u) {
                uint32_t chunk = (max_b - off > 4096u) ? 4096u : (max_b - off);
                if (!raw_read_exact(fd, cl_off + off, io, chunk)) return;
                for (uint32_t pos = 0u; pos + 32u <= chunk; pos += 32u) {
                    const uint8_t *e = io + pos;
                    if (e[0] == 0x00u) goto fat_dcim_found;
                    if (e[0] == 0xe5u || e[11] == 0x0fu) continue;
                    char sname[16]; fat_build_83(e, sname);
                    if ((e[11] & 0x10u) && ascii_ieq(sname, "DCIM")) {
                        dcim_cl = ((uint32_t)rd16_le(e + 20u) << 16) | (uint32_t)rd16_le(e + 26u);
                        break;
                    }
                }
            }
            cl = fat32_next_clus(fd, fat_off, cl);
        }
    } else if (fatsz16 != 0u && root_ent != 0u) {
        uint64_t root_off = fat_off + (uint64_t)nfats * (uint64_t)fatsz16 * (uint64_t)bps;
        uint32_t root_bytes = (uint32_t)root_ent * 32u;
        if (root_bytes > 65536u) root_bytes = 65536u;
        for (uint32_t off = 0u; off < root_bytes && !dcim_cl; off += 4096u) {
            uint32_t chunk = (root_bytes - off > 4096u) ? 4096u : (root_bytes - off);
            if (!raw_read_exact(fd, root_off + off, io, chunk)) return;
            for (uint32_t pos = 0u; pos + 32u <= chunk; pos += 32u) {
                const uint8_t *e = io + pos;
                if (e[0] == 0x00u) goto fat_dcim_found;
                if (e[0] == 0xe5u || e[11] == 0x0fu) continue;
                char sname[16]; fat_build_83(e, sname);
                if ((e[11] & 0x10u) && ascii_ieq(sname, "DCIM")) {
                    dcim_cl = (uint32_t)rd16_le(e + 26u);
                    break;
                }
            }
        }
    }
fat_dcim_found:
    if (dcim_cl < 2u) return;

    /* Pass 1: find highest xxxMSDCF subdir inside /DCIM */
    for (uint32_t cl = dcim_cl, ci = 0u; ci < 16u && cl >= 2u; ci++) {
        uint64_t cl_off = data_off + (uint64_t)(cl - 2u) * (uint64_t)clus_bytes;
        uint32_t max_b = clus_bytes > 262144u ? 262144u : clus_bytes;
        for (uint32_t off = 0u; off < max_b; off += 4096u) {
            uint32_t chunk = (max_b - off > 4096u) ? 4096u : (max_b - off);
            if (!raw_read_exact(fd, cl_off + off, io, chunk)) return;
            for (uint32_t pos = 0u; pos + 32u <= chunk; pos += 32u) {
                const uint8_t *e = io + pos;
                if (e[0] == 0x00u) goto fat_sub_found;
                if (e[0] == 0xe5u || e[11] == 0x0fu) continue;
                char sname[16]; fat_build_83(e, sname);
                if ((e[11] & 0x10u) && is_dcim_subdir(sname)) {
                    char up[16]; str_upper_copy(up, sname, 8u);
                    if (!ctx->best_dir[0] || strcmp(up, ctx->best_dir) > 0) {
                        memcpy(ctx->best_dir, up, 9u);
                        sub_cl = is_fat32
                            ? (((uint32_t)rd16_le(e + 20u) << 16) | (uint32_t)rd16_le(e + 26u))
                            : (uint32_t)rd16_le(e + 26u);
                    }
                }
            }
        }
        cl = is_fat32 ? fat32_next_clus(fd, fat_off, cl) : fat16_next_clus(fd, fat_off, cl);
    }
fat_sub_found:
    if (sub_cl < 2u) return;

    /* Pass 2: find highest 8.3 *.JPG inside subdir */
    for (uint32_t cl = sub_cl, ci = 0u; ci < 64u && cl >= 2u; ci++) {
        uint64_t cl_off = data_off + (uint64_t)(cl - 2u) * (uint64_t)clus_bytes;
        uint32_t max_b = clus_bytes > 262144u ? 262144u : clus_bytes;
        for (uint32_t off = 0u; off < max_b; off += 4096u) {
            uint32_t chunk = (max_b - off > 4096u) ? 4096u : (max_b - off);
            if (!raw_read_exact(fd, cl_off + off, io, chunk)) return;
            for (uint32_t pos = 0u; pos + 32u <= chunk; pos += 32u) {
                const uint8_t *e = io + pos;
                if (e[0] == 0x00u) return;
                if (e[0] == 0xe5u || e[11] == 0x0fu || (e[11] & 0x18u)) continue;
                char sname[16]; fat_build_83(e, sname);
                if (is_dcim_jpg(sname)) {
                    char up[16]; str_upper_copy(up, sname, 12u);
                    if (!ctx->best_file[0] || strcmp(up, ctx->best_file) > 0) {
                        memcpy(ctx->best_file, up, 13u);
                    }
                }
            }
        }
        cl = is_fat32 ? fat32_next_clus(fd, fat_off, cl) : fat16_next_clus(fd, fat_off, cl);
    }
}

static void scan_part_dcim(int fd, uint64_t part_off, DcimScanCtx *ctx) {
    uint8_t vbr[512];
    if (!raw_read_exact(fd, part_off, vbr, 512u)) return;
    if (memcmp(vbr + 3, "EXFAT   ", 8) == 0) {
        scan_exfat_dcim(fd, part_off, vbr, ctx);
    } else if (memcmp(vbr + 82, "FAT32   ", 8) == 0 ||
               memcmp(vbr + 54, "FAT16   ", 8) == 0 ||
               memcmp(vbr + 54, "FAT12   ", 8) == 0 ||
               (vbr[510] == 0x55u && vbr[511] == 0xaau)) {
        scan_fat_dcim(fd, part_off, vbr, ctx);
    }
}

static void scan_raw_dev_dcim(const char *dev, DcimScanCtx *ctx) {
    int fd = open(dev, O_RDONLY);
    if (fd < 0) return;
#ifndef __APPLE__
    (void)posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED);
#endif
    uint8_t lba0[512];
    if (!raw_read_exact(fd, 0ULL, lba0, 512u)) { close(fd); return; }
    if (memcmp(lba0 + 3, "EXFAT   ", 8) == 0) {
        scan_exfat_dcim(fd, 0ULL, lba0, ctx);
    } else if (memcmp(lba0 + 82, "FAT32   ", 8) == 0 ||
               memcmp(lba0 + 54, "FAT16   ", 8) == 0 ||
               memcmp(lba0 + 54, "FAT12   ", 8) == 0) {
        scan_fat_dcim(fd, 0ULL, lba0, ctx);
    } else if (lba0[510] == 0x55u && lba0[511] == 0xaau) {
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
                if (n_ent > 8u) n_ent = 8u;
                if (ent_sz >= 128u && ent_sz <= 512u) {
                    for (uint32_t i = 0u; i < n_ent && !ctx->best_file[0]; i++) {
                        uint8_t pe[128];
                        if (!raw_read_exact(fd, ent_lba * 512ULL + (uint64_t)i * ent_sz, pe, 128u)) break;
                        uint64_t first_lba = rd64_le(pe + 32);
                        if (first_lba > 0ULL) scan_part_dcim(fd, first_lba * 512ULL, ctx);
                    }
                }
            }
        } else {
            int any_part = 0;
            for (int p = 0; p < 4 && !ctx->best_file[0]; p++) {
                const uint8_t *pe = lba0 + 446 + p * 16;
                uint32_t lba = rd32_le(pe + 8);
                if (pe[4] != 0u && lba > 0u) {
                    any_part = 1;
                    scan_part_dcim(fd, (uint64_t)lba * 512ULL, ctx);
                }
            }
            if (!any_part) scan_fat_dcim(fd, 0ULL, lba0, ctx);
        }
    }
    close(fd);
}

static int run_newest_dcim(const char *explicit_dev) {
    DcimScanCtx ctx;
    memset(&ctx, 0, sizeof(ctx));
    if (explicit_dev && explicit_dev[0]) {
        scan_raw_dev_dcim(explicit_dev, &ctx);
    } else {
        static const char *const raw_devs[] = {
            "/dev/mmca1", "/dev/mmca",
            "/dev/mmcblk0p1", "/dev/mmcblk0",
        };
        for (size_t i = 0; i < sizeof(raw_devs) / sizeof(raw_devs[0]) && !ctx.best_file[0]; i++) {
            scan_raw_dev_dcim(raw_devs[i], &ctx);
        }
    }
    if (!ctx.best_dir[0] || !ctx.best_file[0]) return 1;
    write_str(ctx.best_dir);
    write_str("/");
    write_str(ctx.best_file);
    write_str("\n");
    return 0;
}

int main(int argc, char **argv) {
    if (argc >= 2 && strcmp(argv[1], "--newest-dcim") == 0) {
        return run_newest_dcim(argc >= 3 ? argv[2] : NULL);
    }
    if (argc >= 2 && strcmp(argv[1], "--sd-guard") == 0) {
        return run_sd_guard(argc >= 3 ? argv[2] : NULL);
    }
    if (argc >= 3 && strcmp(argv[1], "--scan-wav") == 0) {
        return run_scan_wav(argv[2], argc >= 4 ? argv[3] : NULL);
    }
    if (argc >= 3 && strcmp(argv[1], "--filesize") == 0) {
        struct stat st;
        if (stat(argv[2], &st) != 0) return 1;
        write_u64((uint64_t)st.st_size);
        return 0;
    }
    const char *path = (argc > 1 && argv[1][0]) ? argv[1] : "/tmp";
    struct statvfs st;
    if (statvfs(path, &st) != 0) return 1;
    uint64_t bsz = st.f_frsize ? (uint64_t)st.f_frsize : (uint64_t)st.f_bsize;
    uint64_t free_kb = ((uint64_t)st.f_bavail * bsz) / 1024u;
    write_u64(free_kb);
    return 0;
}
