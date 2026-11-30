# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Fixed-length workload with the call chain spin < middle < _start.

.ifdef SFRAME_ONLY
.cfi_sections .sframe
.endif

.text
.globl _start
.type _start, @function
_start:
.cfi_startproc
	.cfi_undefined %rip
	call middle
	xorl %edi, %edi
	movl $60, %eax
	syscall
.cfi_endproc
.size _start, .-_start

.type middle, @function
middle:
.cfi_startproc
	pushq %rbx
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbx, 0
	call spin
	popq %rbx
	.cfi_restore %rbx
	.cfi_adjust_cfa_offset -8
	ret
.cfi_endproc
.size middle, .-middle

.type spin, @function
spin:
.cfi_startproc
	movl $180000000, %ecx
	xorl %eax, %eax
.Lloop:
	imull $33, %eax, %eax
	addl %ecx, %eax
	decl %ecx
	jnz .Lloop
	ret
.cfi_endproc
.size spin, .-spin

.section .note.GNU-stack,"",@progbits
