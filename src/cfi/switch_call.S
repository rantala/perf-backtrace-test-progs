# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Switch rsp to new_sp while linking caller's frame pointer via rbp.

.text
.globl switch_call
.type switch_call,@function
switch_call:
#ifdef WITH_CFI
	.cfi_startproc
#endif
	pushq %rbp
#ifdef WITH_CFI
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
#endif
	movq %rsp, %rbp
#ifdef WITH_CFI
	.cfi_def_cfa_register %rbp
#endif
	movq %rdi, %rsp
	movq %rdx, %rdi
	call *%rsi
	movq %rbp, %rsp
	popq %rbp
#ifdef WITH_CFI
	.cfi_def_cfa %rsp, 8
#endif
	ret
#ifdef WITH_CFI
	.cfi_endproc
#endif
.size switch_call, .-switch_call

.section .note.GNU-stack,"",@progbits
