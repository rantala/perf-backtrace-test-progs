/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com> */

/*
 * Functions that fault at their first instruction. The interrupted frame's
 * IP is the function's entry address, so the unwinder must look up the CFI
 * at that address and not at IP - 1. Each target directly follows a
 * neighbor whose last instruction runs with a 4 KiB frame, so a lookup at
 * IP - 1 finds a different symbol and a CFA that is off by 4096 bytes.
 */

	.macro neighbor name
	.globl \name
	.type \name, @function
\name:
	.cfi_startproc
	sub $4096, %rsp
	.cfi_adjust_cfa_offset 4096
	test %rdi, %rdi
	jz 1f
	.cfi_remember_state
	add $4096, %rsp
	.cfi_adjust_cfa_offset -4096
	ret
	.cfi_restore_state
1:	ud2
	.cfi_endproc
	.size \name, . - \name
	.endm

	.text

	neighbor fault_ill_neighbor
	.globl fault_ill_target, fault_ill_resume
	.type fault_ill_target, @function
fault_ill_target:
	.cfi_startproc
	ud2
fault_ill_resume:
	mov %rdi, %rax
	ret
	.cfi_endproc
	.size fault_ill_target, . - fault_ill_target

	neighbor fault_segv_neighbor
	.globl fault_segv_target, fault_segv_resume
	.type fault_segv_target, @function
fault_segv_target:
	.cfi_startproc
	mov 0, %rax
fault_segv_resume:
	mov %rdi, %rax
	ret
	.cfi_endproc
	.size fault_segv_target, . - fault_segv_target

	/* The kernel reports the address after int3, inside the function. */
	neighbor fault_trap_neighbor
	.globl fault_trap_target
	.type fault_trap_target, @function
fault_trap_target:
	.cfi_startproc
	int3
	mov %rdi, %rax
	ret
	.cfi_endproc
	.size fault_trap_target, . - fault_trap_target

	.section .note.GNU-stack,"",@progbits
