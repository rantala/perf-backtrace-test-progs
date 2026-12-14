# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Armv7 Arm -> Thumb-2 -> Arm interworking EHABI (.ARM.exidx) fixture.
# Exercises ARM/Thumb state transitions (blx, odd Thumb symtab address with
# even .ARM.exidx entry, and Thumb-2 .pad + .save unwind opcodes).

.syntax unified
.arch armv7-a
.text

.arm
.balign 4
.fnstart
.globl _start
.type _start, %function
_start:
	bl arm_outer
	mov r0, #0
	mov r7, #1
	svc #0
.fnend
.size _start, .-_start

.arm
.balign 4
.fnstart
.globl arm_outer
.type arm_outer, %function
arm_outer:
	push {r4, lr}
	.save {r4, lr}
	ldr r0, =20000000
	blx thumb_mid
	pop {r4, pc}
.fnend
.size arm_outer, .-arm_outer

.thumb
.balign 2
.thumb_func
.fnstart
.globl thumb_mid
.type thumb_mid, %function
thumb_mid:
	push {r4, r5, lr}
	.save {r4, r5, lr}
	sub sp, #28
	.pad #28
	mov r4, r0
	blx arm_leaf
	add r0, r0, r4
	add sp, #28
	pop {r4, r5, pc}
.fnend
.size thumb_mid, .-thumb_mid

.arm
.balign 4
.fnstart
.globl arm_leaf
.type arm_leaf, %function
arm_leaf:
	mov r1, #0
1:
	add r1, r1, #1
	subs r0, r0, #1
	bne 1b
	mov r0, r1
	bx lr
.fnend
.size arm_leaf, .-arm_leaf

.section .note.GNU-stack,"",%progbits
