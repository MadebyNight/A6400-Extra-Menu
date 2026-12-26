#!/usr/bin/env bash
set -euo pipefail

# Build Sony ILCE-6400 (FW 2.00, 2019 & 2021 Universal) V5.6.1-GuardFix Tab 7 (Mods Loader v2)
# Requirements:
#   - Python 3.10+
#   - Zig compiler (`zig` in PATH or `python3 -m ziglang`, e.g. `pip install ziglang`)
#   - Optional: ASSETS_DIR=/path/to/pcm_dir (containing a6400-charo-{connect,shutter,push}.pcm)
#               if you also want standalone ShutterSound_qemu.mod with embedded PCMs.

TOOLS_DIR="$(cd "$(dirname "$0")" && pwd)"
V5_ROOT="$(cd "$TOOLS_DIR/.." && pwd)"
MLV2_SRC="$V5_ROOT/mlv2"
MODS_SRC="$V5_ROOT/mods"
OUT="${OUT_DIR:-$V5_ROOT/build}"
MLV2_OUT="$OUT/mlv2"
PY="${PY:-python3}"
diagnostic=''
if (( $# )); then
    if [[ $# != 2 || $1 != --photo-diagnostic || ! ${2:-} =~ ^(guides|parse|trace|copy)$ || -z ${OUT_DIR:-} || -e $OUT ]]; then
        echo 'Use --photo-diagnostic guides|parse|trace|copy with a new OUT_DIR' >&2
        exit 2
    fi
    diagnostic=$2
fi

if command -v zig >/dev/null 2>&1; then
    zig_cc() { zig cc "$@"; }
    zig_ld() { zig ld.lld "$@"; }
elif "$PY" -m ziglang version >/dev/null 2>&1; then
    zig_cc() { "$PY" -m ziglang cc "$@"; }
    zig_ld() { "$PY" -m ziglang ld.lld "$@"; }
else
    echo "ERROR: Need 'zig' in PATH or Python package 'ziglang' ($PY -m pip install ziglang)" >&2
    exit 1
fi

check_relocs_and_syms() {
    "$PY" - "$1" <<'PYEOF'
import struct, sys
data = open(sys.argv[1], "rb").read()
hdr = struct.unpack_from("<16sHHIIIIIHHHHHH", data)
secs = [struct.unpack_from("<10I", data, hdr[6] + i * 40) for i in range(hdr[-2])]
# SHT_REL=9, SHT_RELA=4; forbid ARM non-PIE relocs: ABS32(2), GOT_BREL(26), GOTOFF(25), GOTPC(24), TARGET1(38), PLT32(27), JUMP_SLOT(22), GLOB_DAT(21)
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

mkdir -p "$OUT" "$OUT/release" "$OUT/lut_packs" "$MLV2_OUT"

common=(-target thumb-linux-gnueabi -mcpu=cortex_a5-neon -mfpu=vfpv3-d16 -mfloat-abi=softfp
        -Xclang -target-feature -Xclang +no-movt
        -Os -ffreestanding -fno-builtin -nostdlib -nostartfiles
        -fno-stack-protector -fno-unwind-tables -fno-asynchronous-unwind-tables -fomit-frame-pointer
        -Wall -Wextra -Werror -Wno-unused-parameter -Wno-unused-command-line-argument)

build_photo() {
    local source target=PhotoScope239.mod label=超宽幅 bss=8192
    local -a sources=(photo_scope_239 photo_scope_239_lossless photo_scope_239_geometry photo_scope_239_guides)
    local -a options=() objects=() link=(--no-gc-sections)
    local -a header=(--hook '0x075c14a4:2de9f04f83b0044602af0d46:photo_scope_239_header')
    if [[ -n $diagnostic ]]; then
        target="PhotoScope239.$diagnostic.smod-test"
        label='照片 2.39:1'
        options=(-ffunction-sections -fdata-sections -fstack-usage -Wno-unused-function)
        link=(--gc-sections -u photo_scope_239_on -u photo_scope_239_off -u photo_scope_239_grid -u photo_scope_239_grid_delete)
        case $diagnostic in
            guides) options+=(-DPHOTO_GUIDES_ONLY); sources=(photo_scope_239 photo_scope_239_guides); header=(); bss=4096 ;;
            copy)
                options+=(-DPHOTO_GUIDES_ONLY -DPHOTO_AFTER_COMMIT -fno-jump-tables)
                sources=(photo_scope_239 photo_scope_239_guides)
                bss=4096
                header=(--hook '0x079dfe9a:b0b582b000af044608463a60:scope_start'
                        --reloc-allowlist "$MODS_SRC/photo_scope_239_copy_reloc.json"
                        --hook '0x075dc43a:0721054620462a46fcf7e3fd:scope_open_result'
                        --hook '0x075dc462:0821044628462246fcf7cffd:scope_close_result'
                        --hook '0x0755794c:d4f8c804d6f8f815b7f31efc:scope_record_result'
                        --hook '0x079bd1a4:2de9f0410d4600af04464049:scope_write_result'
                        --hook '0x079bb770:2de9f041044600af88462549:scope_flush_result'
                        --hook '0x04cf5ac8:2de9f04f0e46a24989b00546:scope_unmount'
                        --hook '0x15b90188:f8b500f5ae363f4b00f57844:scope_menu_delete')
                zig_cc "${common[@]}" "${options[@]}" -fpie -fvisibility=hidden -c "$MODS_SRC/photo_scope_239_after.S" -o "$OUT/after.o"
                zig_cc "${common[@]}" "${options[@]}" -Xclang -target-feature -Xclang -neon -fpie -fvisibility=hidden -c "$V5_ROOT/../integration/tools/photo_scope_239_picture.c" -o "$OUT/picture.o"
                zig_cc "${common[@]}" "${options[@]}" -Xclang -target-feature -Xclang -neon -fpie -fvisibility=hidden -c "$V5_ROOT/../integration/tools/photo_scope_239_preview.c" -o "$OUT/preview.o"
                check_relocs_and_syms "$OUT/after.o"
                check_relocs_and_syms "$OUT/picture.o"
                check_relocs_and_syms "$OUT/preview.o"
                objects+=("$OUT/after.o" "$OUT/picture.o" "$OUT/preview.o")
                link+=(-u scope_start)
                ;;
            parse) options+=(-DPHOTO_PARSE_ONLY); link+=(-u photo_scope_239_header); bss=4096 ;;
            trace) options+=(-DPHOTO_TRACE_ONCE); link+=(-u photo_scope_239_header) ;;
        esac
    fi
    for source in "${sources[@]}"; do
        zig_cc "${common[@]}" "${options[@]}" -Xclang -target-feature -Xclang -neon -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/$source.c" -o "$OUT/$source.o"
        check_relocs_and_syms "$OUT/$source.o"
        objects+=("$OUT/$source.o")
    done
    zig_cc "${common[@]}" "${options[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/photo_scope_239_trampoline.S" -o "$OUT/photo_scope_239_trampoline.o"
    check_relocs_and_syms "$OUT/photo_scope_239_trampoline.o"
    zig_ld --build-id=none "${link[@]}" -T "$MLV2_SRC/mod_v2.ld" "${objects[@]}" "$OUT/photo_scope_239_trampoline.o" -o "$OUT/photo_scope_239.elf"
    check_elf_syms "$OUT/photo_scope_239.elf"
    "$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/photo_scope_239.elf" --name "$label" \
        --on photo_scope_239_on --off photo_scope_239_off --bss "$bss" "${header[@]}" \
        --hook "0x15ad5058:90b599b002af0446002107f12c00:photo_scope_239_grid" \
        --hook "0x15ac0f4a:13f009fa284678f4c2e92046:photo_scope_239_grid_delete" \
        --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
        --out "$OUT/$target" > "$OUT/photo_scope_239_pack.json"
}

if [[ -n $diagnostic ]]; then
    build_photo
    if [[ $diagnostic != copy ]]; then exit 0; fi
fi

# 1. Build mlv2 core, shims, mlv2.req & mlv2_guard_compact.elf
RELOC_SHIM="0x05663800u"
RELOC_VIEW="0x155f6000u"
sed 's/0x05662800/0x05663800/g; s/0x05663000/0x05664000/g' "$MLV2_SRC/shim.ld" > "$MLV2_OUT/shim-reloc.ld"

zig_cc "${common[@]}" -fno-pic -c "$MLV2_SRC/shim.c" -o "$MLV2_OUT/shim.o"
zig_cc "${common[@]}" -fno-pic -c "$MLV2_SRC/mlv2_trampoline.S" -o "$MLV2_OUT/mlv2_trampoline.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/shim.ld" "$MLV2_OUT/shim.o" "$MLV2_OUT/mlv2_trampoline.o" -o "$MLV2_OUT/shim.elf"

zig_cc "${common[@]}" -fno-pic -DMLV2_SHIM_ADDR="$RELOC_SHIM" -DMLV2_VIEW_BASE="$RELOC_VIEW" \
    -c "$MLV2_SRC/shim.c" -o "$MLV2_OUT/shim-reloc.o"
zig_cc "${common[@]}" -fno-pic -DMLV2_SHIM_ADDR="$RELOC_SHIM" -DMLV2_VIEW_BASE="$RELOC_VIEW" \
    -c "$MLV2_SRC/mlv2_trampoline.S" -o "$MLV2_OUT/mlv2_trampoline-reloc.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_OUT/shim-reloc.ld" \
    "$MLV2_OUT/shim-reloc.o" "$MLV2_OUT/mlv2_trampoline-reloc.o" -o "$MLV2_OUT/shim-reloc.elf"

core_options=()
if [[ $diagnostic == copy ]]; then core_options+=(-DMLV2_PHOTO_ALBUM); fi
zig_cc "${common[@]}" "${core_options[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -I"$MLV2_SRC" -c "$MLV2_SRC/core_qemu.c" -o "$MLV2_OUT/core.o"
check_relocs_and_syms "$MLV2_OUT/core.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/core.ld" "$MLV2_OUT/core.o" -o "$MLV2_OUT/core.elf"
check_elf_syms "$MLV2_OUT/core.elf"
"$PY" "$MLV2_SRC/package.py" "$MLV2_OUT" --target ilce_6400

zig_cc -target arm-linux-musleabi -static -Os -s -ffunction-sections -fdata-sections -Wl,--gc-sections \
    -Wall -Wextra -Werror -mcpu=cortex_a5-neon -mfpu=vfpv3-d16 -mfloat-abi=softfp \
    "$MLV2_SRC/mlv2_guard.c" -o "$MLV2_OUT/mlv2_guard_compact.elf"

if [[ $diagnostic == copy ]]; then
    mkdir "$OUT/loader"
    cp "$MLV2_OUT/core.bin" "$MLV2_OUT/mlv2.req" "$OUT/loader/"
    cp "$MLV2_OUT/mlv2_guard_compact.elf" "$OUT/loader/mlv2_guard_arm"
    exit 0
fi

# 2. Generate SD LUT packs & Chinese '模組' tab icon RLE
"$PY" "$TOOLS_DIR/gen_data.py" --packs-only --pack-dir "$OUT/lut_packs"
"$PY" "$TOOLS_DIR/make_tab_icon_zh.py" --out-dir "$OUT"

# 3. Build ModsTabLook (2019 & 2021 FW 2.00)
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/mods_tab_look_qemu.c" -o "$OUT/mtl.o"
check_relocs_and_syms "$OUT/mtl.o"

zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -I"$OUT" -c "$MODS_SRC/mods_tab_look_qemu_tramp.S" -o "$OUT/mtl_tramp_2019.o"
check_relocs_and_syms "$OUT/mtl_tramp_2019.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/mtl.o" "$OUT/mtl_tramp_2019.o" -o "$OUT/mtl_2019.elf"
check_elf_syms "$OUT/mtl_2019.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/mtl_2019.elf" --name "分頁圖示外觀" --auto-on \
    --data-symbol mtl_icon_rle \
    --hook "0x064b5526:f8b500af0d460446fff7e2ff:mtl_hook" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/release/ModsTabLook_2019.mod" > "$OUT/mtl_2019_pack.json"

zig_cc "${common[@]}" -fpie -fvisibility=hidden -DLIBOBJ_2021 -I"$MODS_SRC" -I"$OUT" -c "$MODS_SRC/mods_tab_look_qemu_tramp.S" -o "$OUT/mtl_tramp_2021.o"
check_relocs_and_syms "$OUT/mtl_tramp_2021.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/mtl.o" "$OUT/mtl_tramp_2021.o" -o "$OUT/mtl_2021.elf"
check_elf_syms "$OUT/mtl_2021.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/mtl_2021.elf" --name "分頁圖示外觀" --auto-on \
    --data-symbol mtl_icon_rle \
    --hook "0x064b54b6:f8b500af0d460446fff7e2ff:mtl_hook" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/release/ModsTabLook_2021.mod" > "$OUT/mtl_2021_pack.json"

# 4. Build FilmSimLUT.mod (Universal 2019/2021 — zero libObj.so relocs)
zig_cc "${common[@]}" -fpie -fvisibility=hidden -DTARGET_A6400_V1 -I"$MODS_SRC" -c "$MODS_SRC/film_sim_tab7.c" -o "$OUT/live.o"
zig_cc "${common[@]}" -fpie -fvisibility=hidden -DTARGET_A6400_V1 -I"$MODS_SRC" -c "$MODS_SRC/film_sim_live_trampoline_qemu.S" -o "$OUT/live_tramp.o"
check_relocs_and_syms "$OUT/live.o"
check_relocs_and_syms "$OUT/live_tramp.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/live.o" "$OUT/live_tramp.o" -o "$OUT/live.elf"
check_elf_syms "$OUT/live.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/live.elf" --name "膠片模擬 LUT" \
    --on live_life --bss 45056 --action \
    --hook "0x15bb658c:b0b5044600af132963d8dfe8:live_cs_action" \
    --hook "0x15bb5cd4:b0b500af04460d4688f70af3:live_cs_open" \
    --hook "0x15bb4fe4:b0b5044600afd0f840012146:live_cs_exit" \
    --hook "0x15bb3cb4:98b50c4600af062a55d8dfe8:live_style_to_menu_id" \
    --hook "0x15bb5318:b0b500af0446fff7e0ff70b9:live_cs_boot_enable" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --no-reloc 0x0453efff \
    --data-symbol LIVE_NAMES --data-symbol LIVE_SHORT --data-symbol LIVE_SWATCH \
    --data-symbol LIVE_LUT_IDX --data-symbol EC_GAMMA_STOCK --data-symbol FC_GAMMA_STOCK \
    --data-symbol COLOR_A0_STOCK --data-symbol COLOR_A1_STOCK --data-symbol COLOR_B2_STOCK \
    --data-symbol LIVE_EC --data-symbol LIVE_FC --data-symbol LIVE_A0 \
    --data-symbol LIVE_A1 --data-symbol LIVE_B2 --data-symbol LIVE_REFADR \
    --data-symbol BADGES_ZH --data-symbol PARAM_NAMES \
    --out "$OUT/FilmSimLUT.mod" > "$OUT/live_pack.json"

# 5. Build SD_LUT_Pack.mod (nested submenu mod)
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/sd_lut_pack.c" -o "$OUT/sdpack.o"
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

# 6. Build ShutterSound_2019/2021.mod (V4.3 InfraInput burst + rapid tap, binds external PCMs)
zig_cc "${common[@]}" -fpie -fvisibility=hidden -DSS_EXTERNAL_PCM -I"$MODS_SRC" -c "$MODS_SRC/shutter_sound.c" -o "$OUT/ss_2019.o"
zig_cc "${common[@]}" -fpie -fvisibility=hidden -DSS_EXTERNAL_PCM -I"$MODS_SRC" -c "$MODS_SRC/shutter_sound_tramp.S" -o "$OUT/ss_tramp_2019.o"
check_relocs_and_syms "$OUT/ss_2019.o"
check_relocs_and_syms "$OUT/ss_tramp_2019.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/ss_2019.o" "$OUT/ss_tramp_2019.o" -o "$OUT/ss_2019.elf"
check_elf_syms "$OUT/ss_2019.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/ss_2019.elf" --name "快門聲音" --auto-on \
    --on ss_life --off ss_life --bss 32 \
    --hook "0x05fafc30:b0b582b0054602af0c464068:ss_sound_hook" \
    --hook "0x0655a598:2de9f04184b0044602af0846:ss_event_hook" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --submenu-bss-off 0 --submenu-cfg ss_life \
    --submenu-item "音效來源:0:內建|SD 卡|靜音關閉|原廠預設" \
    --submenu-item "選擇音效:0:日文 Charo|冰冰冰 Bling|iPhone 快門|SD 音效 4|SD 音效 5" \
    --out "$OUT/release/ShutterSound_2019.mod" > "$OUT/ss_2019_pack.json"

zig_cc "${common[@]}" -fpie -fvisibility=hidden -DLIBOBJ_2021 -DSS_EXTERNAL_PCM -I"$MODS_SRC" -c "$MODS_SRC/shutter_sound.c" -o "$OUT/ss_2021.o"
zig_cc "${common[@]}" -fpie -fvisibility=hidden -DLIBOBJ_2021 -DSS_EXTERNAL_PCM -I"$MODS_SRC" -c "$MODS_SRC/shutter_sound_tramp.S" -o "$OUT/ss_tramp_2021.o"
check_relocs_and_syms "$OUT/ss_2021.o"
check_relocs_and_syms "$OUT/ss_tramp_2021.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/ss_2021.o" "$OUT/ss_tramp_2021.o" -o "$OUT/ss_2021.elf"
check_elf_syms "$OUT/ss_2021.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/ss_2021.elf" --name "快門聲音" --auto-on \
    --on ss_life --off ss_life --bss 32 \
    --hook "0x05fafc30:b0b582b0054602af0c464068:ss_sound_hook" \
    --hook "0x0655a528:2de9f04184b0044602af0846:ss_event_hook" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --submenu-bss-off 0 --submenu-cfg ss_life \
    --submenu-item "音效來源:0:內建|SD 卡|靜音關閉|原廠預設" \
    --submenu-item "選擇音效:0:日文 Charo|冰冰冰 Bling|iPhone 快門|SD 音效 4|SD 音效 5" \
    --out "$OUT/release/ShutterSound_2021.mod" > "$OUT/ss_2021_pack.json"

# 7. Build RearLcd60fps.mod
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/rear_lcd_60fps.c" -o "$OUT/rear_lcd_60fps.o"
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/rear_lcd_60fps_trampoline.S" -o "$OUT/rear_lcd_60fps_tramp.o"
check_relocs_and_syms "$OUT/rear_lcd_60fps.o"
check_relocs_and_syms "$OUT/rear_lcd_60fps_tramp.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/rear_lcd_60fps.o" "$OUT/rear_lcd_60fps_tramp.o" -o "$OUT/rear_lcd_60fps.elf"
check_elf_syms "$OUT/rear_lcd_60fps.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/rear_lcd_60fps.elf" --name "螢幕 60fps" --auto-on \
    --on rlcd_on --off rlcd_off --bss 32 \
    --hook "0x0401f204:80b584b002af07f108034ff0ff32:rlcd_hook_backup_read" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/RearLcd60fps.mod" > "$OUT/rear_lcd_60fps_pack.json"

# 8. Build Wifi5GHz.mod
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/wifi_5ghz.c" -o "$OUT/wifi_5ghz.o"
check_relocs_and_syms "$OUT/wifi_5ghz.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/wifi_5ghz.o" -o "$OUT/wifi_5ghz.elf"
check_elf_syms "$OUT/wifi_5ghz.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/wifi_5ghz.elf" --name "5GHz Wi-Fi" --auto-on \
    --on wifi5g_on --off wifi5g_off --bss 16 \
    --out "$OUT/Wifi5GHz.mod" > "$OUT/wifi_5ghz_pack.json"

# 9. Build PerfFix_2019/2021.mod
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/perf_fix.c" -o "$OUT/pf_2019.o"
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/perf_fix_trampoline.S" -o "$OUT/pf_tramp_2019.o"
check_relocs_and_syms "$OUT/pf_2019.o"
check_relocs_and_syms "$OUT/pf_tramp_2019.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/pf_2019.o" "$OUT/pf_tramp_2019.o" -o "$OUT/pf_2019.elf"
check_elf_syms "$OUT/pf_2019.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/pf_2019.elf" --name "UI 60fps 加速" --auto-on \
    --on perf_on --off perf_off --bss 32 \
    --hook "0x060e824c:2de9f04782b002af06468846:pf_hook_set_key_repeat" \
    --hook "0x060ffb88:2de9f04100f5b67500af0446:pf_hook_start_animate" \
    --hook "0x060ffeba:2de9f04700f5b678044600af:pf_hook_init_animate" \
    --hook "0x06132640:f0b583b000afc0f800330446:pf_hook_flex_req_anim" \
    --hook "0x061005ee:2de9f0479a46d0f89c3100af:pf_hook_grid_scroll_dir" \
    --hook "0x06101074:2de9f041044600af0d469046:pf_hook_grid_set_area_pos" \
    --hook "0x061028d2:2de9f04782b002af04461546:pf_hook_grid_scroll_iib" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/release/PerfFix_2019.mod" > "$OUT/pf_2019_pack.json"

zig_cc "${common[@]}" -fpie -fvisibility=hidden -DLIBOBJ_2021 -I"$MODS_SRC" -c "$MODS_SRC/perf_fix.c" -o "$OUT/pf_2021.o"
zig_cc "${common[@]}" -fpie -fvisibility=hidden -DLIBOBJ_2021 -I"$MODS_SRC" -c "$MODS_SRC/perf_fix_trampoline.S" -o "$OUT/pf_tramp_2021.o"
check_relocs_and_syms "$OUT/pf_2021.o"
check_relocs_and_syms "$OUT/pf_tramp_2021.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/pf_2021.o" "$OUT/pf_tramp_2021.o" -o "$OUT/pf_2021.elf"
check_elf_syms "$OUT/pf_2021.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/pf_2021.elf" --name "UI 60fps 加速" --auto-on \
    --on perf_on --off perf_off --bss 32 \
    --hook "0x060e81d4:2de9f04782b002af06468846:pf_hook_set_key_repeat" \
    --hook "0x060ffb10:2de9f04100f5b67500af0446:pf_hook_start_animate" \
    --hook "0x060ffe42:2de9f04700f5b678044600af:pf_hook_init_animate" \
    --hook "0x061325c8:f0b583b000afc0f800330446:pf_hook_flex_req_anim" \
    --hook "0x06100576:2de9f0479a46d0f89c3100af:pf_hook_grid_scroll_dir" \
    --hook "0x06100ffc:2de9f041044600af0d469046:pf_hook_grid_set_area_pos" \
    --hook "0x0610285a:2de9f04782b002af04461546:pf_hook_grid_scroll_iib" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/release/PerfFix_2021.mod" > "$OUT/pf_2021_pack.json"

# 10. Build DisplayCal.mod
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/display_cal.c" -o "$OUT/dcal.o"
check_relocs_and_syms "$OUT/dcal.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/dcal.o" -o "$OUT/dcal.elf"
check_elf_syms "$OUT/dcal.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/dcal.elf" --name "螢幕校色" --auto-on \
    --on dcal_life --off dcal_life --bss 128 \
    --submenu-bss-off 0 --submenu-cfg dcal_life \
    --submenu-item "螢幕校色:4:Apple P3 去綠|D65 標準中性|暖調電影屏|戶外鮮豔|原廠預設" \
    --out "$OUT/DisplayCal.mod" > "$OUT/dcal_pack.json"

# 11. Build Cine422.mod (Universal 2019/2021 4K/1080p Auto-Link 6K->1080p 10-bit 4:2:2 + 4K High-Bitrate, default OFF)
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/cine422.c" -o "$OUT/cine422.o"
check_relocs_and_syms "$OUT/cine422.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/cine422.o" -o "$OUT/cine422.elf"
check_elf_syms "$OUT/cine422.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/cine422.elf" --name "電影 10b 4:2:2" \
    --on cine_on --off cine_off --bss 128 \
    --submenu-bss-off 4 --submenu-cfg cine_cfg \
    --submenu-item "錄影模式:0:6K超採1080 10b|4K高碼率 4:2:0" \
    --submenu-item "4K 碼率:0:原廠 100M|150 Mbps|200 Mbps|240 Mbps" \
    --submenu-item "GOP 結構:0:短GOP無B幀|短 GOP|原廠 GOP" \
    --submenu-item "錄影銳化:0:柔和 50%|原廠預設" \
    --submenu-item "錄影降噪:0:關閉降噪|原廠預設" \
    --out "$OUT/Cine422.mod" > "$OUT/cine422_pack.json"

# PhotoScope239.mod (2019 FW 2.00, default OFF, lossless JPEG crop)
build_photo

# MovieScope235.mod (2019 FW 2.00, saved display mode, initially OFF)
for source in movie_scope_235.c movie_scope_235_trampoline.S; do
    zig_cc "${common[@]}" -Xclang -target-feature -Xclang -neon -fpie -fvisibility=hidden \
        -c "$MODS_SRC/$source" -o "$OUT/$source.o"
    check_relocs_and_syms "$OUT/$source.o"
done
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" \
    "$OUT/movie_scope_235.c.o" "$OUT/movie_scope_235_trampoline.S.o" -o "$OUT/movie_scope_235.elf"
check_elf_syms "$OUT/movie_scope_235.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/movie_scope_235.elf" --name "視頻寬銀幕" \
    --on movie_scope_235_life --off movie_scope_235_life --bss 128 --auto-on \
    --submenu-bss-off 0 --submenu-cfg movie_scope_235_life \
    --submenu-item "構圖輔助:2:2.35:1 參考線|2.35:1 黑幕|關閉" \
    --hook "0x15b204b4:2de9f04395b002af05460e46:movie_scope_235_update" \
    --hook "0x15b20648:05f5445393f858002bf05cff:movie_scope_235_values" \
    --hook "0x061331e4:f0b52ded028b83b000af0446:movie_scope_235_line" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/MovieScope235.mod" > "$OUT/movie_scope_235_pack.json"

# 12. Build SafeReset.mod (Universal 2019/2021 Tab 7 One-Click Safe Factory Reset, default Cancel)
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/safe_reset.c" -o "$OUT/safe_reset.o"
check_relocs_and_syms "$OUT/safe_reset.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/safe_reset.o" -o "$OUT/safe_reset.elf"
check_elf_syms "$OUT/safe_reset.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/safe_reset.elf" --name "安全復位還原" \
    --bss 32 --submenu-bss-off 0 --submenu-cfg safe_reset_cfg \
    --submenu-item "安全復位還原:1:確認還原|取消" \
    --out "$OUT/SafeReset.mod" > "$OUT/safe_reset_pack.json"

# 13. Build SilentShutterUnlock_2019.mod & SilentShutterUnlock_2021.mod (V5.4.6+ Silent Shooting Unlock, default OFF)
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/silent_shutter_unlock.c" -o "$OUT/ssu_2019.o"
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/silent_unlock_tramp.S" -o "$OUT/ssu_tramp_2019.o"
check_relocs_and_syms "$OUT/ssu_2019.o"
check_relocs_and_syms "$OUT/ssu_tramp_2019.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/ssu_tramp_2019.o" "$OUT/ssu_2019.o" -o "$OUT/ssu_2019.elf"
check_elf_syms "$OUT/ssu_2019.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/ssu_2019.elf" --name "靜音快門解鎖" \
    --on ssu_on --off ssu_off --bss 128 \
    --hook "0x06988920:2de9f04104464cf2b60000af:ssu_exc_hook" \
    --data-symbol SILENT_FACTORS --data-symbol TARGET_FEAT_RANGES --data-symbol EXP_FACTOR_RANGES \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/release/SilentShutterUnlock_2019.mod" > "$OUT/ssu_2019_pack.json"

zig_cc "${common[@]}" -fpie -fvisibility=hidden -DLIBOBJ_2021 -I"$MODS_SRC" -c "$MODS_SRC/silent_shutter_unlock.c" -o "$OUT/ssu_2021.o"
zig_cc "${common[@]}" -fpie -fvisibility=hidden -DLIBOBJ_2021 -I"$MODS_SRC" -c "$MODS_SRC/silent_unlock_tramp.S" -o "$OUT/ssu_tramp_2021.o"
check_relocs_and_syms "$OUT/ssu_2021.o"
check_relocs_and_syms "$OUT/ssu_tramp_2021.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/ssu_tramp_2021.o" "$OUT/ssu_2021.o" -o "$OUT/ssu_2021.elf"
check_elf_syms "$OUT/ssu_2021.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/ssu_2021.elf" --name "靜音快門解鎖" \
    --on ssu_on --off ssu_off --bss 128 \
    --hook "0x069888a0:2de9f04104464cf2b60000af:ssu_exc_hook" \
    --data-symbol SILENT_FACTORS --data-symbol TARGET_FEAT_RANGES --data-symbol EXP_FACTOR_RANGES \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/release/SilentShutterUnlock_2021.mod" > "$OUT/ssu_2021_pack.json"

# 14. Build DoubleExp_2019.mod, DoubleExp_2021.mod & dexp_worker.elf (V5.5.0+ Native DRAM Double Exposure + 40% VSync Ghost)
zig_cc "${common[@]}" -fpie -fvisibility=hidden -DTARGET_ILCE6400_8257 -I"$MODS_SRC" -c "$MODS_SRC/double_exp.c" -o "$OUT/dexp_2019.o"
check_relocs_and_syms "$OUT/dexp_2019.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/dexp_2019.o" -o "$OUT/dexp_2019.elf"
check_elf_syms "$OUT/dexp_2019.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/dexp_2019.elf" --name "雙重曝光" \
    --on dexp_on --off dexp_off --bss 32 \
    --submenu-bss-off 0 --submenu-cfg dexp_cfg_changed \
    --submenu-item "混合模式:0:濾色|明亮|平均|加法|黑暗" \
    --submenu-item "拍完行為:0:單次拍完停|連續兩張組" \
    --submenu-item "取景疊層:0:半透明40%|關閉" \
    --hook "0x079dfe9a:b0b582b000af044608463a60:dexp_write_still_hook" \
    --hook "0x06422b9a:2de9f04700f1080800af0446:dexp_vdf_update_hook" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/release/DoubleExp_2019.mod" > "$OUT/dexp_2019_pack.json"

zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/double_exp.c" -o "$OUT/dexp_2021.o"
check_relocs_and_syms "$OUT/dexp_2021.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/dexp_2021.o" -o "$OUT/dexp_2021.elf"
check_elf_syms "$OUT/dexp_2021.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/dexp_2021.elf" --name "雙重曝光" \
    --on dexp_on --off dexp_off --bss 32 \
    --submenu-bss-off 0 --submenu-cfg dexp_cfg_changed \
    --submenu-item "混合模式:0:濾色|明亮|平均|加法|黑暗" \
    --submenu-item "拍完行為:0:單次拍完停|連續兩張組" \
    --submenu-item "取景疊層:0:半透明40%|關閉" \
    --hook "0x079d0a1a:b0b582b000af044608463a60:dexp_write_still_hook" \
    --hook "0x06422b22:2de9f04700f1080800af0446:dexp_vdf_update_hook" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/release/DoubleExp_2021.mod" > "$OUT/dexp_2021_pack.json"

zig_cc -target arm-linux-musleabi -static -O3 -s -fno-exceptions -fno-rtti \
    -ffunction-sections -fdata-sections -Wl,--gc-sections \
    -mcpu=cortex_a5 -mfloat-abi=softfp \
    -I"$V5_ROOT/../vendor" \
    "$MODS_SRC/dexp_worker.cpp" "$V5_ROOT/../vendor/picojpeg.c" "$V5_ROOT/../vendor/jpge.cpp" \
    -o "$OUT/dexp_worker.elf"

# 15. Build LutSwipe_2019.mod & LutSwipe_2021.mod (V5.5.1+ Right-Edge Swipe-Left -> Native ViewCreativeStyle LUT)
zig_cc "${common[@]}" -fpie -fvisibility=hidden -DTARGET_ILCE6400_8257 -I"$MODS_SRC" -c "$MODS_SRC/lut_swipe.c" -o "$OUT/ls_2019.o"
check_relocs_and_syms "$OUT/ls_2019.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/ls_2019.o" -o "$OUT/ls_2019.elf"
check_elf_syms "$OUT/ls_2019.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/ls_2019.elf" --name "右滑喚出 LUT" --auto-on \
    --on ls_on --off ls_off --bss 16 \
    --hook "0x06309ecc:2de9f04788b04ff014090122:ls_press_hook" \
    --hook "0x06309dc0:2de9f04788b04ff014080122:ls_release_hook" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/release/LutSwipe_2019.mod" > "$OUT/ls_2019_pack.json"

zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/lut_swipe.c" -o "$OUT/ls_2021.o"
check_relocs_and_syms "$OUT/ls_2021.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/ls_2021.o" -o "$OUT/ls_2021.elf"
check_elf_syms "$OUT/ls_2021.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/ls_2021.elf" --name "右滑喚出 LUT" --auto-on \
    --on ls_on --off ls_off --bss 16 \
    --hook "0x06309e54:2de9f04788b04ff014090122:ls_press_hook" \
    --hook "0x06309d48:2de9f04788b04ff014080122:ls_release_hook" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --out "$OUT/release/LutSwipe_2021.mod" > "$OUT/ls_2021_pack.json"

# 16. Build FocusBracket_2019.mod & FocusBracket_2021.mod (V5.6.0+ Native Focus Bracketing, default OFF)
zig_cc "${common[@]}" -fpie -fvisibility=hidden -I"$MODS_SRC" -c "$MODS_SRC/focus_bracket.c" -o "$OUT/fb_2019.o"
check_relocs_and_syms "$OUT/fb_2019.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/fb_2019.o" -o "$OUT/fb_2019.elf"
check_elf_syms "$OUT/fb_2019.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/fb_2019.elf" --name "對焦包圍" \
    --on fb_on --off fb_off --bss 32 \
    --hook "0x065bf51c:2de9f04f0d46f5498fb00446:fb_write_still_hook" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --submenu-bss-off 0 --submenu-cfg fb_cfg_changed \
    --submenu-item "拍攝模式:0:風光 5 張|微距 40 張|自訂參數" \
    --submenu-item "步進寬度:2:1 (最細)|2|4 (預設)|6|8|10 (最寬)" \
    --submenu-item "拍攝張數:0:5|15|35|40|60|100" \
    --submenu-item "對焦順序:0:0 -> +|0 -> - -> +" \
    --submenu-item "拍攝間隔:0:最短間隔|1s|2s|3s|5s|10s" \
    --out "$OUT/release/FocusBracket_2019.mod" > "$OUT/fb_2019_pack.json"

zig_cc "${common[@]}" -fpie -fvisibility=hidden -DLIBOBJ_2021 -I"$MODS_SRC" -c "$MODS_SRC/focus_bracket.c" -o "$OUT/fb_2021.o"
check_relocs_and_syms "$OUT/fb_2021.o"
zig_ld --build-id=none --no-gc-sections -T "$MLV2_SRC/mod_v2.ld" "$OUT/fb_2021.o" -o "$OUT/fb_2021.elf"
check_elf_syms "$OUT/fb_2021.elf"
"$PY" "$TOOLS_DIR/pack_mod_v2.py" --elf "$OUT/fb_2021.elf" --name "對焦包圍" \
    --on fb_on --off fb_off --bss 32 \
    --hook "0x065bf4ac:2de9f04f0d46f5498fb00446:fb_write_still_hook" \
    --reloc-layout "$MLV2_SRC/reference_layout_ilce6400.txt" \
    --submenu-bss-off 0 --submenu-cfg fb_cfg_changed \
    --submenu-item "拍攝模式:0:風光 5 張|微距 40 張|自訂參數" \
    --submenu-item "步進寬度:2:1 (最細)|2|4 (預設)|6|8|10 (最寬)" \
    --submenu-item "拍攝張數:0:5|15|35|40|60|100" \
    --submenu-item "對焦順序:0:0 -> +|0 -> - -> +" \
    --submenu-item "拍攝間隔:0:最短間隔|1s|2s|3s|5s|10s" \
    --out "$OUT/release/FocusBracket_2021.mod" > "$OUT/fb_2021_pack.json"

# 17. Build freekb.elf (--sd-guard exFAT/FAT32/FAT16 killswitch + --scan-wav) & reset_stock_isp.elf helpers
zig_cc -target arm-linux-musleabi -static -Os -s -ffunction-sections -fdata-sections -Wl,--gc-sections \
    -Wall -Wextra -Werror -mcpu=cortex_a5-neon -mfpu=vfpv3-d16 -mfloat-abi=softfp \
    "$TOOLS_DIR/freekb.c" -o "$OUT/freekb.elf"

zig_cc -target arm-linux-gnueabi -mcpu=cortex_a5-neon -mfpu=vfpv3-d16 -mfloat-abi=softfp \
    -static -Os -ffreestanding -fno-builtin -nostdlib -e _start \
    -Wl,--gc-sections -ffunction-sections -fdata-sections \
    -I"$MODS_SRC" "$TOOLS_DIR/reset_stock_isp.c" -o "$OUT/reset_stock_isp.elf"

echo "=== BUILD V5.6.1-GUARDFIX TAB 7 OK ($OUT) ==="
ls -lh "$MLV2_OUT/core.bin" "$MLV2_OUT/mlv2.req" "$MLV2_OUT/mlv2_guard_compact.elf" \
       "$OUT/freekb.elf" "$OUT/dexp_worker.elf" "$OUT/reset_stock_isp.elf" \
       "$OUT"/*.mod "$OUT"/release/*.mod "$OUT"/lut_packs/*.bin
