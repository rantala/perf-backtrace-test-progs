// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
// main -> outer -> bridge -> caller_32 -> wrapper_32 -> spin_32
// main -> outer -> bridge -> caller_64 -> wrapper_64 -> spin_64
// Model libmvec's post-alignment register saves without vector instructions.
// caller_32 needs the restored %rbx and caller_64 needs the restored %r14.
// The fixed control saves both before masking %rsp.

.text
.globl bridge
.type bridge,@function
bridge:
	.cfi_startproc
	pushq %rdi
	.cfi_adjust_cfa_offset 8
	call caller_32
	movq (%rsp), %rdi
	call caller_64
	popq %rdi
	.cfi_adjust_cfa_offset -8
	ret
	.cfi_endproc
.size bridge, .-bridge

.macro realign width, base
.type caller_\width,@function
caller_\width:
	.cfi_startproc
	pushq \base
	.cfi_def_cfa_offset 16
	.cfi_offset \base, -16
	movq %rsp, \base
	.cfi_def_cfa_register \base
	// Two known entry alignments for the same wrapper. Keep the loop
	// count above both calls, independent of the leaf's register usage.
	andq $-64, %rsp
	subq $16, %rsp
	movq %rdi, (%rsp)
	call wrapper_\width
	movq (%rsp), %rdi
	subq $16, %rsp
	call wrapper_\width
	movq \base, %rsp
	.cfi_def_cfa_register %rsp
	popq \base
	.cfi_def_cfa_offset 8
	.cfi_restore \base
	ret
	.cfi_endproc
.size caller_\width, .-caller_\width

.type wrapper_\width,@function
wrapper_\width:
	.cfi_startproc
	pushq %rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
#ifdef FIXED_SAVES
	pushq %rbx
	.cfi_offset %rbx, -24
	pushq %r14
	.cfi_offset %r14, -32
	andq $-\width, %rsp
	subq $\width, %rsp
#else
	andq $-\width, %rsp
	subq $\width, %rsp
	// DW_CFA_expression: (breg6(0) & const1s(-width)) - const1u(offset).
	pushq %rbx
	.cfi_escape 0x10, 3, 8, 0x76, 0, 0x09, (256-\width), 0x1a, 0x08, (\width+8), 0x1c
	pushq %r14
	.cfi_escape 0x10, 14, 8, 0x76, 0, 0x09, (256-\width), 0x1a, 0x08, (\width+16), 0x1c
#endif
	xorl %ebx, %ebx
	xorl %r14d, %r14d
	call spin_\width
#ifdef FIXED_SAVES
	leaq -16(%rbp), %rsp
#endif
	popq %r14
	.cfi_restore %r14
	popq %rbx
	.cfi_restore %rbx
	leave
	.cfi_def_cfa %rsp, 8
	.cfi_restore %rbp
	ret
	.cfi_endproc
.size wrapper_\width, .-wrapper_\width

.type spin_\width,@function
spin_\width:
	.cfi_startproc
	xorl %eax, %eax
.Lloop_\width:
	imulq $33, %rax, %rax
	addq %rdi, %rax
	subq $1, %rdi
	jnz .Lloop_\width
	ret
	.cfi_endproc
.size spin_\width, .-spin_\width
.endm

realign 32, %rbx
realign 64, %r14

.section .note.GNU-stack,"",@progbits
