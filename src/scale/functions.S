# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Generate the table, symbols and FDEs together. Vary the frame size
# from 1 to 15 words so the unwind rows change between functions.
.text
.globl scale_functions
.pushsection .data.rel.ro.local,"aw",@progbits
.p2align 3
.type scale_functions, @object
.size scale_functions, FUNCTIONS * 8
scale_functions:
.popsection

.macro scale_function
	.pushsection .data.rel.ro.local
	.quad scale_fn_\@
	.popsection

	.type scale_fn_\@, @function
scale_fn_\@:
	.cfi_startproc
	endbr64
	.set frame, 8 + (\@ % 8) * 16
	subq $frame, %rsp
	.cfi_adjust_cfa_offset frame
	movl $30000, %eax
1:	subl $1, %eax
	jnz 1b
	addq $frame, %rsp
	.cfi_adjust_cfa_offset -frame
	ret
	.cfi_endproc
	.size scale_fn_\@, .-scale_fn_\@
.endm

.rept FUNCTIONS
	scale_function
.endr

.section .note.GNU-stack,"",@progbits
