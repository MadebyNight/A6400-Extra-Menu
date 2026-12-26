.syntax unified
.thumb
.section .text

#ifdef LIBOBJ_2021
#define SSU_EXC_RESUME 0x069888ad
#else
/* 2019 FW 2.00 libObj.so (+0x80 vs 2021, byte-verified) */
#define SSU_EXC_RESUME 0x0698892d
#endif

.balign 4
.global ssu_exc_hook
.thumb_func
ssu_exc_hook:
    push {r0-r3, r12, lr}
    mov r0, r1
    mov r1, r3
    bl ssu_should_bypass
    cmp r0, #0
    pop {r0-r3, r12, lr}
    beq .Lrun_stock
    movs r0, #0
    bx lr
.Lrun_stock:
    push.w {r4, r5, r6, r7, r8, lr}
    mov r4, r0
    movw r0, #0xc0b6
    add r7, sp, #0
    ldr r12, .Lexc_resume
    bx r12
.align 2
.Lexc_resume:
    .word SSU_EXC_RESUME
