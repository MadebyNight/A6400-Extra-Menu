#ifndef STOCK_ISP_MATRIX_H
#define STOCK_ISP_MATRIX_H

static uint32_t fnv1a_32(const uint8_t *p, uint32_t n) {
    uint32_t h = 2166136261u;
    for (uint32_t i = 0; i < n; i++) {
        h ^= p[i];
        h *= 16777619u;
    }
    return h;
}

/* Structural validation for a live Sony BIONZ X Q10 3x3 color matrix (.bss, populated at runtime
 * from per-unit factory sensor calibration EEPROM, e.g. a0[0]=1267 [0x04f3] or 1241 [0x04d9]). */
static int is_valid_q10_matrix(const int16_t m[9]) {
    int any_nz = 0;
    for (int r = 0; r < 3; r++) {
        int32_t sum = 0;
        for (int c = 0; c < 3; c++) {
            int32_t v = (int32_t)m[r * 3 + c];
            if (v < -3000 || v > 3000) return 0;
            if (v != 0) any_nz = 1;
            sum += v;
        }
        if (sum < 512 || sum > 1536) return 0; /* Q10 unity ~1024 +/- 50% (rejects 0 / junk) */
    }
    return any_nz;
}

static const char PERSIST_STOCK_MAT[] = "/tmp/a6400-stock-mat.bin";

/* Factory stock A0 on Sony ILCE-6400 (per-unit calibration ~1241..1267 on R/B, ~1116 on G)
 * ALWAYS has cc_tuning == 0xffff (3D LUT OFF) and tight diagonal bounds that reject ALL 10
 * built-in film LUTs and custom LUTs if Sony's CamShadow persisted a LUT across power-off! */
static int is_clean_factory_a0(const int16_t a0[9], uint16_t cc_val) {
    if (cc_val != 0xffffu) return 0;
    if (!is_valid_q10_matrix(a0)) return 0;
    if (a0[0] < 1150 || a0[0] > 1330) return 0;
    if (a0[4] < 1030 || a0[4] > 1210) return 0;
    if (a0[8] < 1150 || a0[8] > 1330) return 0;
    return 1;
}

static inline int load_persist_stock_mat(volatile int16_t a0[9], volatile int16_t a1[9], volatile int16_t b2[9]) {
    int fd = (int)sc3(5, (long)PERSIST_STOCK_MAT, 0, 0);
    if (fd < 0) return 0;
    uint8_t b[64];
    long r = sc3(3, fd, (long)b, 64);
    sc3(6, fd, 0, 0);
    if (r < 64 || b[0] != 'S' || b[1] != 'M' || b[2] != 'A' || b[3] != 'T') return 0;
    uint32_t want = (uint32_t)b[60] | ((uint32_t)b[61] << 8) |
                    ((uint32_t)b[62] << 16) | ((uint32_t)b[63] << 24);
    if (fnv1a_32(b, 60u) != want) return 0;
    int16_t t0[9], t1[9], t2[9];
    for (int i = 0; i < 9; i++) {
        t0[i] = (int16_t)((uint16_t)b[4 + i * 2] | ((uint16_t)b[5 + i * 2] << 8));
        t1[i] = (int16_t)((uint16_t)b[22 + i * 2] | ((uint16_t)b[23 + i * 2] << 8));
        t2[i] = (int16_t)((uint16_t)b[40 + i * 2] | ((uint16_t)b[41 + i * 2] << 8));
    }
    if (!is_clean_factory_a0(t0, 0xffffu) || !is_valid_q10_matrix(t1) || !is_valid_q10_matrix(t2)) return 0;
    for (int i = 0; i < 9; i++) {
        a0[i] = t0[i];
        a1[i] = t1[i];
        b2[i] = t2[i];
    }
    return 1;
}

#endif
