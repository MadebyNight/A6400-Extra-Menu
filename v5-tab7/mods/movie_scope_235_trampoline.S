.syntax unified
.thumb
.section .text

.macro save_arguments
    push {r0-r4, lr}
    sub sp, sp, #8
    vmrs r4, fpscr
    str r4, [sp]
    vpush {d0-d7}
.endm
.macro restore_arguments
    vpop {d0-d7}
    ldr r4, [sp]
    vmsr fpscr, r4
    add sp, sp, #8
    pop {r0-r4, lr}
.endm

.balign 4
.global movie_scope_235_update
.hidden movie_scope_235_update
.thumb_func
movie_scope_235_update:
    push {r4, lr}
    bl movie_scope_235_original_update
    save_arguments
    bl movie_scope_235_finished
    restore_arguments
    pop {r4, pc}

.balign 4
.thumb_func
movie_scope_235_original_update:
    push {r4-r9, lr}
    sub sp, sp, #0x54
    add r7, sp, #8
    mov r5, r0
    mov r6, r1
    ldr.w pc, [pc, #0]
    .word 0x15B204C1

.balign 4
.global movie_scope_235_values
.hidden movie_scope_235_values
.thumb_func
movie_scope_235_values:
    save_arguments
    mov r0, r5
    mov r1, r7
    mov r2, r8
    bl movie_scope_235_adjust
    restore_arguments
    add.w r3, r5, #0x3100
    ldrb.w r0, [r3, #0x58]
    ldr r12, 1f
    blx r12
    ldr.w pc, 2f
    .balign 4
2:  .word 0x15B20655
1:  .word 0x15B4C50D

.balign 4
.global movie_scope_235_original_line
.hidden movie_scope_235_original_line
.thumb_func
movie_scope_235_original_line:
    push {r4-r7, lr}
    vpush {d8}
    sub sp, sp, #12
    add r7, sp, #0
    mov r4, r0
    ldr.w pc, [pc, #0]
    .word 0x061331F1
