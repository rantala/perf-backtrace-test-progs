# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Standalone RV64 Zcmt fixture. cm.jalt links ra to pc+2 and jumps through
# the jvt table. No D extension, so the encoding does not collide with Zcd.

#ifdef ZCMT_RAW
.equ riscv_zcmt_untagged, 1
#endif

.text
.p2align 6
.globl riscv_jvt
.type riscv_jvt, @object
riscv_jvt:
	.rept 33
	.dword spin
	.endr
.size riscv_jvt, .-riscv_jvt

.globl _start
.type _start, @function
_start:
.cfi_startproc
	.cfi_undefined ra
	lla t0, riscv_jvt
	csrw 0x017, t0			# jvt, mode 0. The address is 64-byte aligned.
	li s0, 42
	li a0, 200000000
	jal ra, riscv_zcmt
	addi a0, s0, -42
	li a7, 93
	ecall
.cfi_endproc
.size _start, .-_start

# No CFI. cm.jalt index 32 overwrites ra with pc+2. The caller's ra is in
# the stack slot. s0 is cleared so it is not a live frame pointer.
.globl riscv_zcmt
.type riscv_zcmt, @function
riscv_zcmt:
.option norvc
	addi sp, sp, -16
	sd ra, 8(sp)
	sd s0, 0(sp)
	li s0, 0
	.insn 2, 0xa082			# cm.jalt 32
	ld ra, 8(sp)
	ld s0, 0(sp)
	addi sp, sp, 16
	ret
.option rvc
.size riscv_zcmt, .-riscv_zcmt

.globl spin
.type spin, @function
spin:
.cfi_startproc
	addi a0, a0, -1
	bnez a0, spin
	ret
.cfi_endproc
.size spin, .-spin

.section .note.GNU-stack,"",@progbits
