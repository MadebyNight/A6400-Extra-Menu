.syntax unified
.thumb
.section .text

#if defined(TARGET_A6100) && defined(LIBOBJ_2021)
/* ILCE-6100 FW 1.00 2021-08-10 libObj.so (base 0x05c1f000, -0x78 vs 2019) */
#define PF_WS_GET_INST        0x0620fd31
#define PF_RET_SET_KEY_REPEAT 0x05fef1e1
#define PF_RET_START_ANIMATE  0x06006b1d
#define PF_RET_INIT_ANIMATE   0x06006e4f
#define PF_RET_FLEX_REQ_ANIM  0x060395d5
#define PF_RET_GRID_SCROLLDIR 0x06007583
#define PF_RET_GRID_AREAPOS   0x06008009
#define PF_RET_GRID_SCROLLIIB 0x06009867
#elif defined(TARGET_A6100)
/* ILCE-6100 FW 1.00 2019 libObj.so (base 0x05c1f000) */
#define PF_WS_GET_INST        0x0620fda9
#define PF_RET_SET_KEY_REPEAT 0x05fef259
#define PF_RET_START_ANIMATE  0x06006b95
#define PF_RET_INIT_ANIMATE   0x06006ec7
#define PF_RET_FLEX_REQ_ANIM  0x0603964d
#define PF_RET_GRID_SCROLLDIR 0x060075fb
#define PF_RET_GRID_AREAPOS   0x06008081
#define PF_RET_GRID_SCROLLIIB 0x060098df
#elif defined(LIBOBJ_2021)
#define PF_WS_GET_INST        0x06308d31
#define PF_RET_SET_KEY_REPEAT 0x060e81e1
#define PF_RET_START_ANIMATE  0x060ffb1d
#define PF_RET_INIT_ANIMATE   0x060ffe4f
#define PF_RET_FLEX_REQ_ANIM  0x061325d5
#define PF_RET_GRID_SCROLLDIR 0x06100583
#define PF_RET_GRID_AREAPOS   0x06101009
#define PF_RET_GRID_SCROLLIIB 0x06102867
#else
/* 2019 FW 2.00 libObj.so (+0x78 vs 2021, byte-verified on all 8 targets) */
#define PF_WS_GET_INST        0x06308da9
#define PF_RET_SET_KEY_REPEAT 0x060e8259
#define PF_RET_START_ANIMATE  0x060ffb95
#define PF_RET_INIT_ANIMATE   0x060ffec7
#define PF_RET_FLEX_REQ_ANIM  0x0613264d
#define PF_RET_GRID_SCROLLDIR 0x061005fb
#define PF_RET_GRID_AREAPOS   0x06101081
#define PF_RET_GRID_SCROLLIIB 0x061028df
#endif

.balign 4
.global pf_get_widget_system
.hidden pf_get_widget_system
.thumb_func
pf_get_widget_system:
    ldr r3, .Lws_get_inst
    bx r3
.align 2
.Lws_get_inst:
    .word PF_WS_GET_INST

.balign 4
.global pf_orig_set_key_repeat
.hidden pf_orig_set_key_repeat
.thumb_func
pf_orig_set_key_repeat:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    sub sp, #8
    add r7, sp, #8
    mov r6, r0
    mov r8, r1
    ldr.w pc, [pc, #0]
    .word PF_RET_SET_KEY_REPEAT

.balign 4
.global pf_orig_start_animate
.hidden pf_orig_start_animate
.thumb_func
pf_orig_start_animate:
    stmdb sp!, {r4, r5, r6, r7, r8, lr}
    add.w r5, r0, #364
    add r7, sp, #0
    mov r4, r0
    ldr.w pc, [pc, #0]
    .word PF_RET_START_ANIMATE

.balign 4
.global pf_orig_init_animate
.hidden pf_orig_init_animate
.thumb_func
pf_orig_init_animate:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    add.w r8, r0, #364
    mov r4, r0
    add r7, sp, #0
    ldr.w pc, [pc, #0]
    .word PF_RET_INIT_ANIMATE

.balign 4
.global pf_orig_flex_req_anim
.hidden pf_orig_flex_req_anim
.thumb_func
pf_orig_flex_req_anim:
    push {r4, r5, r6, r7, lr}
    sub sp, #12
    add r7, sp, #0
    str.w r3, [r0, #768]
    mov r4, r0
    ldr.w pc, [pc, #0]
    .word PF_RET_FLEX_REQ_ANIM

.balign 4
.global pf_orig_grid_scroll_dir
.hidden pf_orig_grid_scroll_dir
.thumb_func
pf_orig_grid_scroll_dir:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    mov sl, r3
    ldr.w r3, [r0, #412]
    add r7, sp, #0
    ldr.w pc, [pc, #0]
    .word PF_RET_GRID_SCROLLDIR

.balign 4
.global pf_orig_grid_set_area_pos
.hidden pf_orig_grid_set_area_pos
.thumb_func
pf_orig_grid_set_area_pos:
    stmdb sp!, {r4, r5, r6, r7, r8, lr}
    mov r4, r0
    add r7, sp, #0
    mov r5, r1
    mov r8, r2
    ldr.w pc, [pc, #0]
    .word PF_RET_GRID_AREAPOS

.balign 4
.global pf_orig_grid_scroll_iib
.hidden pf_orig_grid_scroll_iib
.thumb_func
pf_orig_grid_scroll_iib:
    stmdb sp!, {r4, r5, r6, r7, r8, r9, sl, lr}
    sub sp, #8
    add r7, sp, #8
    mov r4, r0
    mov r5, r2
    ldr.w pc, [pc, #0]
    .word PF_RET_GRID_SCROLLIIB

.section .note.GNU-stack,"",%progbits
