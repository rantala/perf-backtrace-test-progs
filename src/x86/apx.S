// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
//
// APX extended general purpose registers in CFI. DWARF numbers 130-145 are
// %r16-%r31 in the x86-64 psABI. The registers are caller-saved, so the
// leaf spin, which does not touch %r16, says so with DW_CFA_same_value.
// Without that rule, an unwinder may treat it as undefined in the caller.
// Both cases use %r16: GNU readelf rejects DW_CFA_same_value for r131.
//
//   apx_ra:  spin > apx_ra > main
//            The return address is moved to %r16 (DW_CFA_register rip, r130)
//            and its stack slot is cleared while spin runs.
//   apx_cfa: spin > apx_cfa > main
//            The CFA is %r16 (DW_CFA_def_cfa r130, 0) while %rsp is
//            aligned down to 64 bytes and %rbp is cleared.

.text
.p2align 4
.globl apx_ra
.type apx_ra,@function
apx_ra:
	.cfi_startproc
	subq $8, %rsp
	.cfi_adjust_cfa_offset 8
	movq 8(%rsp), %r16
	.cfi_register %rip, %r16
	movq $0, 8(%rsp)
	call spin
	movq %r16, 8(%rsp)
	.cfi_offset %rip, -8
	addq $8, %rsp
	.cfi_adjust_cfa_offset -8
	ret
	.cfi_endproc
.size apx_ra, .-apx_ra

.p2align 4
.globl apx_cfa
.type apx_cfa,@function
apx_cfa:
	.cfi_startproc
	pushq %rbp
	.cfi_adjust_cfa_offset 8
	.cfi_offset %rbp, -16
	leaq 16(%rsp), %r16
	.cfi_def_cfa %r16, 0
	andq $-64, %rsp
	subq $64, %rsp
	xorl %ebp, %ebp
	call spin
	leaq -16(%r16), %rsp
	.cfi_def_cfa %rsp, 16
	popq %rbp
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbp
	ret
	.cfi_endproc
.size apx_cfa, .-apx_cfa

.p2align 4
.globl spin
.type spin,@function
spin:
	.cfi_startproc
	.cfi_same_value %r16
	movl $2000000, %ecx
	xorl %eax, %eax
1:	movq %rax, %rdx
	shrq $3, %rdx
	xorq %rcx, %rdx
	addq %rdx, %rax
	subq $1, %rcx
	jnz 1b
	ret
	.cfi_endproc
.size spin, .-spin

.section .note.GNU-stack,"",@progbits
