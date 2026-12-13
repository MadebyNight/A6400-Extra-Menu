.syntax unified
.thumb
.section .text

.macro observer name
.balign 4
.global scope_\name
.hidden scope_\name
.thumb_func
scope_\name:
    push {r0-r3, r12, lr}
.endm

.macro resume address
    .balign 4
    ldr.w pc, [pc, #0]
    .word \address
.endm

observer start
    mov r0, r3
    bl scope_note_start
    pop {r0-r3, r12, lr}
    push {r4, r5, r7, lr}
    sub sp, #8
    add r7, sp, #0
    mov r4, r0
    mov r0, r1
    str r2, [r7]
    resume 0x079dfea7

observer open_result
    mov r1, r5
    mov r2, r6
    mov r3, r8
    bl scope_note_open
    pop {r0-r3, r12, lr}
    movs r1, #7
    mov r5, r0
    mov r0, r4
    mov r2, r5
    ldr r12, 1f
    blx r12
    resume 0x075dc447
1:  .word 0x075d900d

observer close_result
    mov r1, r4
    bl scope_note_close
    pop {r0-r3, r12, lr}
    movs r1, #8
    mov r4, r0
    mov r0, r5
    mov r2, r4
    ldr r12, 1f
    blx r12
    resume 0x075dc46f
1:  .word 0x075d900d

observer record_result
    ldr.w r0, [r6, #0x5f8]
    ldr.w r1, [r6, #0x4e4]
    bl scope_note_record
    pop {r0-r3, r12, lr}
    ldr.w r0, [r4, #0x4c8]
    ldr.w r1, [r6, #0x5f8]
    ldr r12, 1f
    blx r12
    resume 0x07557959
1:  .word 0x0790f195

observer write_result
    bl scope_note_write
    pop {r0-r3, r12, lr}
    push {r4-r8, lr}
    mov r5, r1
    add r7, sp, #0
    mov r4, r0
    ldr r1, 1f
    ldr r1, [r1]
    resume 0x079bd1b1
1:  .word 0x079bd2b0

observer flush_result
    bl scope_note_flush
    pop {r0-r3, r12, lr}
    push {r4-r8, lr}
    mov r4, r0
    add r7, sp, #0
    mov r8, r1
    ldr r1, 1f
    ldr r1, [r1]
    resume 0x079bb77d
1:  .word 0x079bb810

observer unmount
    bl scope_note_unmount
    pop {r0-r3, r12, lr}
    push {r4-r11, lr}
    mov r6, r1
    ldr r1, 1f
    ldr r1, [r1]
    sub sp, #36
    mov r5, r0
    resume 0x04cf5ad5
1:  .word 0x04cf5d58

observer menu_delete
    bl scope_menu_close
    pop {r0-r3, r12, lr}
    push {r3-r7, lr}
    add.w r6, r0, #0x15c00
    ldr r3, 1f
    ldr r3, [r3]
    add.w r4, r0, #0xf800
    resume 0x15b90195
1:  .word 0x15b9028c
