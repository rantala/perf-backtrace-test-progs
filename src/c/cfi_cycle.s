# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Robustness / negative CFI cases:
#   cfi_self_cycle:  CFA = rsp + 0, saved RIP points back to cfi_self_cycle
#                    (tests cycle detection / max_stack termination)
#   cfi_bad_ra:      saved RIP on stack is 0xdeadbeef00000000 (unmapped)
#   cfi_missing_cfa: FDE defines no CFA rule at all (tests missing-cfa-rule)

.text

.globl cfi_self_cycle
.type cfi_self_cycle, @function
cfi_self_cycle:
.cfi_startproc simple
	.cfi_def_cfa %rsp, 8
	.cfi_offset %rip, -8
	leaq .Lcycle_pc(%rip), %rax
	pushq %rax
	# Self-referential CFA: CFA = rsp + 0, RA at [CFA + 0] (= .Lcycle_pc).
	# Stack is 16-byte aligned for spin(); every unwind step loops here.
	.cfi_def_cfa %rsp, 0
	.cfi_offset %rip, 0
	# Keep both the saved PC and saved PC - 1 inside the same row.
	nop
.Lcycle_pc:
	call spin
	addq $8, %rsp
	.cfi_def_cfa %rsp, 8
	.cfi_offset %rip, -8
	ret
.cfi_endproc
.size cfi_self_cycle, .-cfi_self_cycle

.globl cfi_bad_ra
.type cfi_bad_ra, @function
cfi_bad_ra:
.cfi_startproc simple
	.cfi_def_cfa %rsp, 8
	.cfi_offset %rip, -8
	movabsq $0xdeadbeef00000000, %rax
	pushq %rax
	.cfi_def_cfa %rsp, 8
	.cfi_offset %rip, -8
	subq $8, %rsp
	.cfi_def_cfa_offset 16
	call spin
	addq $16, %rsp
	.cfi_def_cfa_offset 8
	ret
.cfi_endproc
.size cfi_bad_ra, .-cfi_bad_ra

.globl cfi_missing_cfa
.type cfi_missing_cfa, @function
cfi_missing_cfa:
.cfi_startproc simple
	# Intentionally omit every .cfi_def_cfa* rule so CFA stays undefined.
	subq $8, %rsp
	call spin
	addq $8, %rsp
	ret
.cfi_endproc
.size cfi_missing_cfa, .-cfi_missing_cfa

.section .note.GNU-stack,"",@progbits
