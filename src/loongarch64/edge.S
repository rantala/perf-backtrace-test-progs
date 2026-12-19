# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# LoongArch LP64. $r1 is ra and $r3 is the default CFA register. The
# wrapper saves both ra and fp, then clears fp, and has no CFI.
# la_frame: _start -> la_frame -> spin
# Spell out the entire initial CFA rule with both GNU as and Clang.

.text
.globl _start
.type _start, @function
_start:
.cfi_startproc simple
	.cfi_return_column $r1
	.cfi_def_cfa $r3, 0
	.cfi_undefined $r1
	li.d $a0, 200000000
	bl la_frame
	li.d $a7, 93
	syscall 0
.cfi_endproc
.size _start, .-_start

.globl la_frame
.type la_frame, @function
la_frame:
	addi.d $sp, $sp, -16
	st.d $ra, $sp, 8
	st.d $fp, $sp, 0
	move $fp, $zero
	bl spin
	ld.d $fp, $sp, 0
	ld.d $ra, $sp, 8
	addi.d $sp, $sp, 16
	ret
.size la_frame, .-la_frame

.globl spin
.type spin, @function
spin:
.cfi_startproc simple
	.cfi_return_column $r1
	.cfi_def_cfa $r3, 0
	addi.d $a0, $a0, -1
	bnez $a0, spin
	ret
.cfi_endproc
.size spin, .-spin

.section .note.GNU-stack,"",@progbits
