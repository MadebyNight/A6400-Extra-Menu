.syntax unified
.thumb
.section .text

/* Header helper arguments include stack values. Preserve them and every argument
 * register while the crop runs. The original prologue is replayed verbatim.
 */
.balign 4
.global photo_scope_239_header
.hidden photo_scope_239_header
.thumb_func
photo_scope_239_header:
    push {r0-r4, lr}
    sub sp, sp, #8
    vmrs r4, fpscr
    str r4, [sp]
    vpush {d0-d7}
    mov r0, r1
    bl photo_scope_239_before_header
    vpop {d0-d7}
    ldr r4, [sp]
    vmsr fpscr, r4
    add sp, sp, #8
    pop {r0-r4, lr}

.global photo_scope_239_original_header
.hidden photo_scope_239_original_header
.thumb_func
photo_scope_239_original_header:
    push {r4-r11, lr}
    sub sp, #12
    mov r4, r0
    add r7, sp, #8
    mov r5, r1
    ldr.w pc, [pc, #0]
    .word 0x075c14b1
