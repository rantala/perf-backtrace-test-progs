# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# ARM EHABI unwind opcodes that the other armhf fixtures do not use. The
# functions have no DWARF CFI, so only .ARM.exidx and .ARM.extab describe
# them. Each one calls spin (src/arm/ehabi_main.c).
#
#   ehabi_vsave:   .vsave {d8-d9} after VPUSH (0xc9 0x81)
#   ehabi_fstmfdx: D8-D9 saved as if by FSTMFDX (0xb3 0x81), whose format
#                  word makes the save area 20 bytes
#   ehabi_setfp:   .setfp r11, sp, #4 (0x9b, vsp = r11), then %sp aligned
#                  down to 64 bytes
#   ehabi_bigpad:  .pad #1088, which needs 0xb2 with a ULEB128 operand
#   ehabi_long:    __aeabi_unwind_cpp_pr1 entry in .ARM.extab
#   ehabi_generic: __gxx_personality_v0 entry in .ARM.extab, whose
#                  opcodes follow the personality pointer in the compact
#                  format and are followed by the LSDA

.syntax unified
.arch armv7-a
.fpu vfpv3-d16
.arm
.text

.p2align 2
.globl _start
.type _start, %function
_start:
	.fnstart
	.cantunwind
	ldr r0, [sp]
	add r1, sp, #4
	bic sp, sp, #7
	bl main
	mov r7, #1
	svc #0
	.fnend
.size _start, .-_start

.p2align 2
.globl ehabi_vsave
.type ehabi_vsave, %function
ehabi_vsave:
	.fnstart
	push {r4, lr}
	.save {r4, lr}
	vpush {d8, d9}
	.vsave {d8, d9}
	vmov.f64 d8, #1.0
	vmov.f64 d9, #2.0
	bl spin
	vpop {d8, d9}
	pop {r4, pc}
	.fnend
.size ehabi_vsave, .-ehabi_vsave

.p2align 2
.globl ehabi_fstmfdx
.type ehabi_fstmfdx, %function
ehabi_fstmfdx:
	.fnstart
	push {r4, r5, lr}
	.save {r4, r5, lr}
	# FSTMFDX stores D8, D9 and a format word above them. With the three
	# core registers, sp stays 8-byte aligned at the call.
	sub sp, sp, #4
	vpush {d8, d9}
	.unwind_raw 20, 0xb3, 0x81
	bl spin
	vpop {d8, d9}
	add sp, sp, #4
	pop {r4, r5, pc}
	.fnend
.size ehabi_fstmfdx, .-ehabi_fstmfdx

.p2align 2
.globl ehabi_setfp
.type ehabi_setfp, %function
ehabi_setfp:
	.fnstart
	push {r4, r11, lr}
	.save {r4, r11, lr}
	add r11, sp, #4
	.setfp r11, sp, #4
	mov r4, sp
	bic r4, r4, #63
	sub sp, r4, #64
	bl spin
	sub sp, r11, #4
	pop {r4, r11, pc}
	.fnend
.size ehabi_setfp, .-ehabi_setfp

.p2align 2
.globl ehabi_bigpad
.type ehabi_bigpad, %function
ehabi_bigpad:
	.fnstart
	push {r4, lr}
	.save {r4, lr}
	sub sp, sp, #1088
	.pad #1088
	bl spin
	add sp, sp, #1088
	pop {r4, pc}
	.fnend
.size ehabi_bigpad, .-ehabi_bigpad

.p2align 2
.globl ehabi_long
.type ehabi_long, %function
ehabi_long:
	.fnstart
	.personalityindex 1
	push {r4, r5, lr}
	.save {r4, r5, lr}
	sub sp, sp, #12
	.pad #12
	bl spin
	add sp, sp, #12
	pop {r4, r5, pc}
	.fnend
.size ehabi_long, .-ehabi_long

.p2align 2
.globl ehabi_generic
.type ehabi_generic, %function
ehabi_generic:
	.fnstart
	.personality __gxx_personality_v0
	push {r4, lr}
	.save {r4, lr}
	sub sp, sp, #8
	.pad #8
	bl spin
	add sp, sp, #8
	pop {r4, pc}
	.handlerdata
	.word 0			@ LSDA
	.text
	.fnend
.size ehabi_generic, .-ehabi_generic

# Personality routines referenced by the tables. There is no C++ runtime and
# nothing raises exceptions, so they only report failure (_URC_FAILURE).
.macro personality name
.p2align 2
.globl \name
.type \name, %function
\name:
	.fnstart
	.cantunwind
	mov r0, #9
	bx lr
	.fnend
.size \name, .-\name
.endm

personality __gxx_personality_v0
personality __aeabi_unwind_cpp_pr0
personality __aeabi_unwind_cpp_pr1

.section .note.GNU-stack,"",%progbits
