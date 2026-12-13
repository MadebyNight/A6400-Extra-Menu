.syntax unified
.thumb
.section .text

#ifndef PHOTO_GUIDES_ONLY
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
#endif

.balign 4
.global photo_scope_239_original_grid
.hidden photo_scope_239_original_grid
.thumb_func
photo_scope_239_original_grid:
    push {r4, r7, lr}
    sub sp, sp, #100
    add r7, sp, #8
    mov r4, r0
    movs r1, #0
    add.w r0, r7, #0x2C
    .balign 4
    ldr.w pc, [pc, #0]
    .word 0x15AD5067
    nop

.balign 4
.global photo_scope_239_grid_delete
.hidden photo_scope_239_grid_delete
.thumb_func
photo_scope_239_grid_delete:
    push {r0-r4, lr}
    sub sp, sp, #8
    vmrs r4, fpscr
    str r4, [sp]
    vpush {d0-d7}
    mov r0, r5
    bl photo_scope_239_grid_destroy
    vpop {d0-d7}
    ldr r4, [sp]
    vmsr fpscr, r4
    add sp, sp, #8
    pop {r0-r4, lr}
    ldr r12, 1f
    blx r12
    mov r0, r5
    ldr r12, 2f
    blx r12
    mov r0, r4
    ldr.w pc, 3f
.balign 4
1:  .word 0x15AD4361
2:  .word 0x157392D8
3:  .word 0x15AC0F57
    nop
