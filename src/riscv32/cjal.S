# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# RV32 C.JAL links ra to pc+2. The same 16-bit encoding is C.ADDIW on RV64,
# so this fixture is a separate ELF32 binary.

.text
.globl _start
.type _start, @function
_start:
.cfi_startproc
	.cfi_undefined ra
	li s0, 42
	li a0, 200000000
	jal ra, riscv_c_jal
	addi a0, s0, -42
	li a7, 93
	ecall
.cfi_endproc
.size _start, .-_start

# No CFI. c.swsp saves the caller's ra. c.jal then sets ra to pc+2.
.globl riscv_c_jal
.type riscv_c_jal, @function
riscv_c_jal:
	addi sp, sp, -16
	c.swsp ra, 12(sp)
	c.jal spin
	c.lwsp ra, 12(sp)
	addi sp, sp, 16
	ret
.size riscv_c_jal, .-riscv_c_jal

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
