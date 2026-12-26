.syntax unified
.thumb
.section .text

/* 1. Trampoline for ObjSystemSound check @ libObj.so+0x297c30 (ref 0x05fafc30).
 * Original 12 bytes: b0b5 82b0 0546 02af 0c46 4068
 */
.balign 4
.global ss_original_sound_check
.hidden ss_original_sound_check
.thumb_func
ss_original_sound_check:
    push {r4, r5, r7, lr}
    sub sp, #8
    mov r5, r0
    add r7, sp, #8
    mov r4, r1
    ldr r0, [r0, #4]
    ldr.w pc, [pc, #0]
#ifdef TARGET_A6100
    .word 0x05eb6c3d
#else
    .word 0x05fafc3d
#endif

/* 2. Trampoline for EventManager::push @ libObj.so+0x842598 (2019) / +0x842528 (2021).
 * Original 12 bytes: 2de9f041 84b0 0446 02af 0846
 */
.balign 4
.global ss_original_event_push
.hidden ss_original_event_push
.thumb_func
ss_original_event_push:
    push.w {r4, r5, r6, r7, r8, lr}
    sub sp, #16
    mov r4, r0
    add r7, sp, #8
    mov r0, r1
    ldr.w pc, [pc, #0]
#if defined(TARGET_A6100) && defined(LIBOBJ_2021)
    .word 0x06461535
#elif defined(TARGET_A6100)
    .word 0x064615a5
#elif defined(LIBOBJ_2021)
    .word 0x0655a535
#else
    .word 0x0655a5a5
#endif

/* Emit a $t boundary so pack_mod_v2 does not merge the literal word with .rodata */
.thumb_func
_ss_tramp_t_sep:
    nop
    nop

#ifndef SS_EXTERNAL_PCM
/* Embedded V4.3 3-Sound Sony 24 kHz SDS ADPCM shutter payloads:
 *   Slot 0 (0x32): 日文 Charo     (a6400-charo-connect.pcm, 24,768 B)
 *   Slot 1 (0x33): 冰冰冰 Bling   (a6400-charo-shutter.pcm, 29,760 B)
 *   Slot 2 (0x34): iPhone 快門    (a6400-charo-push.pcm,    18,560 B)
 */
.section .rodata.ss_bins, "a"
.balign 4
.global ss_charo_pcm
.hidden ss_charo_pcm
ss_charo_pcm:
    .incbin "a6400-charo-connect.pcm"

.balign 4
.global ss_bling_pcm
.hidden ss_bling_pcm
ss_bling_pcm:
    .incbin "a6400-charo-shutter.pcm"

.balign 4
.global ss_iphone_pcm
.hidden ss_iphone_pcm
ss_iphone_pcm:
    .incbin "a6400-charo-push.pcm"
#endif
