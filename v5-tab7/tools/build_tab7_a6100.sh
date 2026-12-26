#!/bin/sh
set -eu

# Build Sony ILCE-6100 (A6100 FW 1.00) V5.3.0 Tab 7 (Mods Loader v2 + 8 .mod modules)
# Requirements:
#   - Python 3.10+
#   - Zig compiler (`zig` in PATH or `python3 -m ziglang`)
#   - Optional: ASSETS_DIR=/path/to/pcm_dir (a6400-charo-{connect,shutter,push}.pcm)

TOOLS_DIR="$(cd "$(dirname "$0")" && pwd)"
V5_ROOT="$(cd "$TOOLS_DIR/.." && pwd)"
MLV2_SRC="$V5_ROOT/mlv2"
MODS_SRC="$V5_ROOT/mods"
OUT="${OUT_DIR:-$V5_ROOT/build_a6100}"
MLV2_OUT="$OUT/mlv2"
LAYOUT="$MLV2_SRC/reference_layout_ilce6100.txt"
PY="${PY:-python3}"

if command -v zig >/dev/null 2>&1; then
    zig_cc() { zig cc "$@"; }
    zig_ld() { zig ld.lld "$@"; }
elif "$PY" -m ziglang version >/dev/null 2>&1; then
    zig_cc() { "$PY" -m ziglang cc "$@"; }
    zig_ld() { "$PY" -m ziglang ld.lld "$@"; }
else
    echo "ERROR: Need 'zig' in PATH or Python package 'ziglang'" >&2
    exit 1
fi

check_relocs_and_syms() {
    "$PY" - "$1" <<'PYEOF'
import struct, sys
data = open(sys.argv[1], "rb").read()
hdr = struct.unpack_from("<16sHHIIIIIHHHHHH", data)
secs = [struct.unpack_from("<10I", data, hdr[6] + i * 40) for i in range(hdr[-2])]
BAD = {2: "R_ARM_ABS32", 21: "R_ARM_GLOB_DAT", 22: "R_ARM_JUMP_SLOT", 24: "R_ARM_GOTPC",
       25: "R_ARM_GOTOFF32", 26: "R_ARM_GOT_BREL", 27: "R_ARM_PLT32", 38: "R_ARM_TARGET1"}
for sec in secs:
    if sec[1] == 9:
        for off in range(0, sec[5], 8):
            r_off, r_info = struct.unpack_from("<II", data, sec[4] + off)
            rt = r_info & 0xff
            if rt in BAD:
                raise SystemExit(f"ERROR: {sys.argv[1]} has non-PIE reloc {BAD[rt]} at {r_off:#x}")
PYEOF
}

check_elf_syms() {
    "$PY" - "$1" <<'PYEOF'
import struct, sys
data = open(sys.argv[1], "rb").read()
hdr = struct.unpack_from("<16sHHIIIIIHHHHHH", data)
secs = [struct.unpack_from("<10I", data, hdr[6] + i * 40) for i in range(hdr[-2])]
FORBIDDEN = {"memcpy", "memset", "__aeabi_memcpy", "__aeabi_memset", "__aeabi_idiv",
             "__aeabi_uidiv", "__aeabi_ldivmod", "__aeabi_uldivmod"}
for sec in secs:
    if sec[1] == 2:
        strs = data[secs[sec[6]][4]:secs[sec[6]][4] + secs[sec[6]][5]]
        for off in range(0, sec[5], 16):
            st_name, st_val, _, _, _, shndx = struct.unpack_from("<IIIBBH", data, sec[4] + off)
            if shndx == 0 and st_name:
                name = strs[st_name:strs.index(0, st_name)].decode(errors="replace")
                if name in FORBIDDEN:
                    raise SystemExit(f"ERROR: {sys.argv[1]} has forbidden runtime helper {name}")
PYEOF
}

check_no_neon() {
    if command -v readelf >/dev/null 2>&1; then
        if readelf -A "$1" 2>/dev/null | grep -q "Tag_Advanced_SIMD_arch"; then
            echo "ERROR: NEON attribute found in $1" >&2
            exit 1
        fi
    fi
}

mkdir -p "$OUT" "$OUT/lut_packs" "$MLV2_OUT"

COMMON="-target thumb-linux-gnueabi -mcpu=cortex_a5-neon -mfloat-abi=softfp -Xclang -target-feature -Xclang +no-movt -Os -ffreestanding -fno-builtin -nostdlib -nostartfiles -fno-stack-protector -fno-unwind-tables -fno-asynchronous-unwind-tables -fomit-frame-pointer -Wall -Wextra -Werror -Wno-unused-parameter -Wno-unused-command-line-argument"

# 1. Build mlv2 core, shims, mlv2.req & mlv2_guard_compact.elf
RELOC_SHIM="0x05663800u"
RELOC_VIEW="0x155f6000u"
sed 's/0x05662800/0x05663800/g; s/0x05663000/0x05664000/g' "$MLV2_SRC/shim.ld" > "$MLV2_OUT/shim-reloc.ld"

zig_cc $COMMON -fno-pic -DMLV2_TARGET_A6100 -c "$MLV2_SRC/shim.c" -o "$MLV2_OUT/shim.o"
zig_cc $COMMON -fno-pic -DMLV2_TARGET_A6100 -c "$MLV2_SRC/mlv2_trampoline.S" -o "$MLV2_OUT/mlv2_trampoline.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/shim.ld" "$MLV2_OUT/shim.o" "$MLV2_OUT/mlv2_trampoline.o" -o "$MLV2_OUT/shim.elf"

zig_cc $COMMON -fno-pic -DMLV2_TARGET_A6100 -DMLV2_SHIM_ADDR="$RELOC_SHIM" -DMLV2_VIEW_BASE="$RELOC_VIEW" \
    -c "$MLV2_SRC/shim.c" -o "$MLV2_OUT/shim-reloc.o"
zig_cc $COMMON -fno-pic -DMLV2_TARGET_A6100 -DMLV2_SHIM_ADDR="$RELOC_SHIM" -DMLV2_VIEW_BASE="$RELOC_VIEW" \
    -c "$MLV2_SRC/mlv2_trampoline.S" -o "$MLV2_OUT/mlv2_trampoline-reloc.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_OUT/shim-reloc.ld" \
    "$MLV2_OUT/shim-reloc.o" "$MLV2_OUT/mlv2_trampoline-reloc.o" -o "$MLV2_OUT/shim-reloc.elf"

zig_cc $COMMON -fpie -fvisibility=hidden -DMLV2_TARGET_A6100 -I"$MODS_SRC" -I"$MLV2_SRC" \
    -c "$MLV2_SRC/core_qemu.c" -o "$MLV2_OUT/core.o"
check_relocs_and_syms "$MLV2_OUT/core.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/core.ld" "$MLV2_OUT/core.o" -o "$MLV2_OUT/core.elf"
check_elf_syms "$MLV2_OUT/core.elf"
"$PY" "$MLV2_SRC/package.py" "$MLV2_OUT" --target a6100

zig_cc -target arm-linux-musleabi -static -Os -s -ffunction-sections -fdata-sections -Wl,--gc-sections \
    -Wall -Wextra -Werror -mcpu=cortex_a5-neon -mfloat-abi=softfp -DMLV2_TARGET_A6100 \
    "$MLV2_SRC/mlv2_guard.c" -o "$MLV2_OUT/mlv2_guard_compact.elf"

# 2. Generate SD LUT packs & Chinese tab icon RLE
"$PY" "$TOOLS_DIR/gen_data.py" --packs-only --pack-dir "$OUT/lut_packs"
"$PY" "$TOOLS_DIR/make_tab_icon_zh.py" --out-dir "$OUT"

# 3. Build ModsTabLook_{2019,2021}.mod (A6100)
zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 -I"$MODS_SRC" -c "$MODS_SRC/mods_tab_look_qemu.c" -o "$OUT/mtl.o"
check_relocs_and_syms "$OUT/mtl.o"
for rev in 2019 2021; do
    if [ "$rev" = "2021" ]; then
        REV_FLAG="-DLIBOBJ_2021"
        MTL_VA="0x063bc4b6"
    else
        REV_FLAG=""
        MTL_VA="0x063bc526"
    fi
    zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 $REV_FLAG -I"$MODS_SRC" -I"$OUT" -c "$MODS_SRC/mods_tab_look_qemu_tramp.S" -o "$OUT/mtl_tramp_${rev}.o"
    check_relocs_and_syms "$OUT/mtl_tramp_${rev}.o"
    zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/mtl.o" "$OUT/mtl_tramp_${rev}.o" -o "$OUT/mtl_${rev}.elf"
    check_elf_syms "$OUT/mtl_${rev}.elf"
    "$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/mtl_${rev}.elf" --name "分頁圖示外觀" --auto-on \
        --data-symbol mtl_icon_rle \
        --hook "${MTL_VA}:f8b500af0d460446fff7e2ff:mtl_hook" \
        --reloc-layout "$LAYOUT" \
        --out "$OUT/ModsTabLook_${rev}.mod" > "$OUT/mtl_${rev}_pack.json"
done

# 4. Build FilmSimLUT.mod (A6100)
zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 -I"$MODS_SRC" -c "$MODS_SRC/film_sim_tab7.c" -o "$OUT/live.o"
zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 -I"$MODS_SRC" -c "$MODS_SRC/film_sim_live_trampoline_qemu.S" -o "$OUT/live_tramp.o"
check_relocs_and_syms "$OUT/live.o"
check_relocs_and_syms "$OUT/live_tramp.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/live.o" "$OUT/live_tramp.o" -o "$OUT/live.elf"
check_elf_syms "$OUT/live.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/live.elf" --name "膠片模擬 LUT" \
    --on live_life --bss 45056 --action \
    --hook "0x156e7ba4:b0b5044600af132963d8dfe8:live_cs_action" \
    --hook "0x156e72ec:b0b500af04460d4687f7aef4:live_cs_open" \
    --hook "0x156e65f8:b0b5044600afd0f840012146:live_cs_exit" \
    --hook "0x156e52c8:98b50c4600af062a55d8dfe8:live_style_to_menu_id" \
    --hook "0x156e692c:b0b500af0446fff7e0ff70b9:live_cs_boot_enable" \
    --reloc-layout "$LAYOUT" \
    --no-reloc 0x0453efff \
    --data-symbol LIVE_NAMES --data-symbol LIVE_SHORT --data-symbol LIVE_SWATCH \
    --data-symbol LIVE_LUT_IDX --data-symbol EC_GAMMA_STOCK --data-symbol FC_GAMMA_STOCK \
    --data-symbol COLOR_A0_STOCK --data-symbol COLOR_A1_STOCK --data-symbol COLOR_B2_STOCK \
    --data-symbol LIVE_EC --data-symbol LIVE_FC --data-symbol LIVE_A0 \
    --data-symbol LIVE_A1 --data-symbol LIVE_B2 --data-symbol LIVE_REFADR \
    --data-symbol BADGES_ZH --data-symbol PARAM_NAMES \
    --out "$OUT/FilmSimLUT.mod" > "$OUT/live_pack.json"

# 5. Build SD_LUT_Pack.mod
zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 -I"$MODS_SRC" -c "$MODS_SRC/sd_lut_pack.c" -o "$OUT/sdpack.o"
check_relocs_and_syms "$OUT/sdpack.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/sdpack.o" -o "$OUT/sdpack.elf"
check_elf_syms "$OUT/sdpack.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/sdpack.elf" --name "載入 SD LUT 包" --auto-on \
    --on sdpack_life --off sdpack_life --bss 8 \
    --submenu-bss-off 0 --submenu-cfg sdpack_life \
    --submenu-item "SD LUT 包:0:全10款膠片|富士+拍立得|柯達+愛克發|黑白經典|純SD卡 18格" \
    --submenu-item "對比度:0:0 標準|+1 銳利|+2 高反差|-1 柔和" \
    --submenu-item "飽和度:0:0 標準|+1 鮮豔|-1 淡雅" \
    --submenu-item "套用強度:0:100% 全效|75% 適中|50% 輕微" \
    --submenu-item "LUT 快捷鍵:0:長按 MENU|長按 C1|長按 C2(刪)|長按 AEL|關閉" \
    --out "$OUT/SD_LUT_Pack.mod" > "$OUT/sdpack_pack.json"

# 6. Build ShutterSound_{2019,2021}.mod (A6100, external PCMs)
for rev in 2019 2021; do
    if [ "$rev" = "2021" ]; then
        REV_FLAG="-DLIBOBJ_2021"
        SS_EV_VA="0x06461528"
    else
        REV_FLAG=""
        SS_EV_VA="0x06461598"
    fi
    zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 $REV_FLAG -DSS_EXTERNAL_PCM -I"$MODS_SRC" -c "$MODS_SRC/shutter_sound.c" -o "$OUT/ss_${rev}.o"
    zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 $REV_FLAG -DSS_EXTERNAL_PCM -I"$MODS_SRC" -c "$MODS_SRC/shutter_sound_tramp.S" -o "$OUT/ss_tramp_${rev}.o"
    check_relocs_and_syms "$OUT/ss_${rev}.o"
    check_relocs_and_syms "$OUT/ss_tramp_${rev}.o"
    zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/ss_${rev}.o" "$OUT/ss_tramp_${rev}.o" -o "$OUT/ss_${rev}.elf"
    check_elf_syms "$OUT/ss_${rev}.elf"
    "$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/ss_${rev}.elf" --name "快門聲音" --auto-on \
        --on ss_life --off ss_life --bss 32 \
        --hook "0x05eb6c30:b0b582b0054602af0c464068:ss_sound_hook" \
        --hook "${SS_EV_VA}:2de9f04184b0044602af0846:ss_event_hook" \
        --reloc-layout "$LAYOUT" \
        --no-reloc 0x0b070302 \
        --submenu-bss-off 0 --submenu-cfg ss_life \
        --submenu-item "音效來源:0:內建|SD 卡|靜音關閉|原廠預設" \
        --submenu-item "選擇音效:0:日文 Charo|冰冰冰 Bling|iPhone 快門|SD 音效 4|SD 音效 5" \
        --out "$OUT/ShutterSound_${rev}.mod" > "$OUT/ss_${rev}_pack.json"
done

if [ -n "${ASSETS_DIR:-}" ] && [ -d "$ASSETS_DIR" ]; then
    mkdir -p "$OUT/pcm"
    cp -f "$ASSETS_DIR"/a6400-charo-*.pcm "$OUT/pcm/" 2>/dev/null || true
fi

# 7. Build RearLcd60fps.mod (A6100)
zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 -I"$MODS_SRC" -c "$MODS_SRC/rear_lcd_60fps.c" -o "$OUT/rear_lcd_60fps.o"
zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 -I"$MODS_SRC" -c "$MODS_SRC/rear_lcd_60fps_trampoline.S" -o "$OUT/rear_lcd_60fps_tramp.o"
check_relocs_and_syms "$OUT/rear_lcd_60fps.o"
check_relocs_and_syms "$OUT/rear_lcd_60fps_tramp.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/rear_lcd_60fps.o" "$OUT/rear_lcd_60fps_tramp.o" -o "$OUT/rear_lcd_60fps.elf"
check_elf_syms "$OUT/rear_lcd_60fps.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/rear_lcd_60fps.elf" --name "螢幕 60fps" --auto-on \
    --on rlcd_on --off rlcd_off --bss 32 \
    --hook "0x0407b204:80b584b002af07f108034ff0ff32:rlcd_hook_backup_read" \
    --reloc-layout "$LAYOUT" \
    --out "$OUT/RearLcd60fps.mod" > "$OUT/rear_lcd_60fps_pack.json"

# 8. Build Wifi5GHz.mod
zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 -I"$MODS_SRC" -c "$MODS_SRC/wifi_5ghz.c" -o "$OUT/wifi_5ghz.o"
check_relocs_and_syms "$OUT/wifi_5ghz.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/wifi_5ghz.o" -o "$OUT/wifi_5ghz.elf"
check_elf_syms "$OUT/wifi_5ghz.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/wifi_5ghz.elf" --name "5GHz Wi-Fi" --auto-on \
    --on wifi5g_on --off wifi5g_off --bss 16 \
    --out "$OUT/Wifi5GHz.mod" > "$OUT/wifi_5ghz_pack.json"

# 9. Build PerfFix_{2019,2021}.mod (A6100)
zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 -I"$MODS_SRC" -c "$MODS_SRC/perf_fix.c" -o "$OUT/pf.o"
check_relocs_and_syms "$OUT/pf.o"
for rev in 2019 2021; do
    if [ "$rev" = "2021" ]; then
        REV_FLAG="-DLIBOBJ_2021"
        H1="0x05fef1d4"; H2="0x06006b10"; H3="0x06006e42"; H4="0x060395c8"
        H5="0x06007576"; H6="0x06007ffc"; H7="0x0600985a"
    else
        REV_FLAG=""
        H1="0x05fef24c"; H2="0x06006b88"; H3="0x06006eba"; H4="0x06039640"
        H5="0x060075ee"; H6="0x06008074"; H7="0x060098d2"
    fi
    zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 $REV_FLAG -I"$MODS_SRC" -c "$MODS_SRC/perf_fix_trampoline.S" -o "$OUT/pf_tramp_${rev}.o"
    check_relocs_and_syms "$OUT/pf_tramp_${rev}.o"
    zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/pf.o" "$OUT/pf_tramp_${rev}.o" -o "$OUT/pf_${rev}.elf"
    check_elf_syms "$OUT/pf_${rev}.elf"
    "$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/pf_${rev}.elf" --name "UI 60fps 加速" --auto-on \
        --on perf_on --off perf_off --bss 32 \
        --hook "${H1}:2de9f04782b002af06468846:pf_hook_set_key_repeat" \
        --hook "${H2}:2de9f04100f5b67500af0446:pf_hook_start_animate" \
        --hook "${H3}:2de9f04700f5b678044600af:pf_hook_init_animate" \
        --hook "${H4}:f0b583b000afc0f800330446:pf_hook_flex_req_anim" \
        --hook "${H5}:2de9f0479a46d0f89c3100af:pf_hook_grid_scroll_dir" \
        --hook "${H6}:2de9f041044600af0d469046:pf_hook_grid_set_area_pos" \
        --hook "${H7}:2de9f04782b002af04461546:pf_hook_grid_scroll_iib" \
        --reloc-layout "$LAYOUT" \
        --out "$OUT/PerfFix_${rev}.mod" > "$OUT/pf_${rev}_pack.json"
done

# 10. Build DisplayCal.mod
zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 -I"$MODS_SRC" -c "$MODS_SRC/display_cal.c" -o "$OUT/dcal.o"
check_relocs_and_syms "$OUT/dcal.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/dcal.o" -o "$OUT/dcal.elf"
check_elf_syms "$OUT/dcal.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/dcal.elf" --name "螢幕校色" --auto-on \
    --on dcal_life --off dcal_life --bss 128 \
    --submenu-bss-off 0 --submenu-cfg dcal_life \
    --submenu-item "螢幕校色:4:Apple P3 去綠|D65 標準中性|暖調電影屏|戶外鮮豔|原廠預設" \
    --out "$OUT/DisplayCal.mod" > "$OUT/dcal_pack.json"

# 10b. Build A6100_PP_Unlock.mod (100% RAM-only S-Log / Picture Profile + Gamma Display Assist, 2019+2021 universal, hooks=0)
zig_cc $COMMON -fpie -fvisibility=hidden -DTARGET_A6100 -I"$MODS_SRC" -c "$MODS_SRC/a6100_pp_unlock.c" -o "$OUT/pp_unlock.o"
check_relocs_and_syms "$OUT/pp_unlock.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/pp_unlock.o" -o "$OUT/pp_unlock.elf"
check_elf_syms "$OUT/pp_unlock.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/pp_unlock.elf" --name "解鎖 S-Log / PP" \
    --on pp_on --off pp_off --bss 1024 \
    --out "$OUT/A6100_PP_Unlock.mod" > "$OUT/pp_unlock_pack.json"

# 11. Build freekb.elf & reset_stock_isp.elf helpers
zig_cc -target arm-linux-musleabi -static -Os -s -ffunction-sections -fdata-sections -Wl,--gc-sections \
    -Wall -Wextra -Werror -mcpu=cortex_a5-neon -mfloat-abi=softfp \
    "$TOOLS_DIR/freekb.c" -o "$OUT/freekb.elf"

zig_cc -target arm-linux-gnueabi -mcpu=cortex_a5-neon -mfloat-abi=softfp \
    -static -Os -ffreestanding -fno-builtin -nostdlib -e _start \
    -Wl,--gc-sections -ffunction-sections -fdata-sections \
    -I"$MODS_SRC" "$TOOLS_DIR/reset_stock_isp.c" -o "$OUT/reset_stock_isp.elf"

# 12. Verify NO NEON across all compiled ELFs and C objects
for f in "$MLV2_OUT"/*.elf "$OUT"/*.elf "$MLV2_OUT"/core.o "$OUT"/mtl.o "$OUT"/live.o "$OUT"/sdpack.o "$OUT"/ss_2019.o "$OUT"/ss_2021.o "$OUT"/rear_lcd_60fps.o "$OUT"/wifi_5ghz.o "$OUT"/pf.o "$OUT"/dcal.o "$OUT"/pp_unlock.o; do
    check_no_neon "$f"
done

echo "=== BUILD A6100 V5.3.1 UNIVERSAL (2019+2021) TAB 7 OK ($OUT) ==="
ls -lh "$MLV2_OUT/core.bin" "$MLV2_OUT/mlv2.req" "$MLV2_OUT/mlv2_guard_compact.elf" \
       "$OUT/freekb.elf" "$OUT/reset_stock_isp.elf" "$OUT"/*.mod "$OUT"/lut_packs/*.bin
