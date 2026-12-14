# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Hand-crafted DW_CFA_expression / DW_CFA_val_expression (for %rip and %rbp),
# signed DWARF expression opcodes, and multi-hop DW_CFA_register fixtures.

.text

# 1. DW_CFA_expression for %rip pointing to a relocated RA slot at 0(%rsp)
#    while CFA-8 (40(%rsp)) is zeroed during spin:
#    bregx(7, 4) + (((-(-24 |> abs) / 3) >>a 1) + ((-4 < 0) - 1)) = rsp + 0.
.globl cfi_expr_rip
.type cfi_expr_rip,@function
cfi_expr_rip:
	.cfi_startproc
	subq $40, %rsp
	.cfi_def_cfa_offset 48
	movq 40(%rsp), %rax
	movq %rax, 0(%rsp)
	movq $0, 40(%rsp)
	# DW_CFA_expression (0x10), reg=16 (rip), len=18
	.cfi_escape 0x10, 0x10, 18, \
		0x92, 0x07, 0x04, \
		0x11, 0x68, 0x19, 0x1f, \
		0x33, 0x1b, 0x31, 0x26, \
		0x12, 0x30, 0x2d, 0x31, 0x1c, 0x22, \
		0x22
	call spin
	movq 0(%rsp), %rdx
	movq %rdx, 40(%rsp)
	.cfi_offset %rip, -8
	addq $40, %rsp
	.cfi_def_cfa_offset 8
	ret
	.cfi_endproc
.size cfi_expr_rip, .-cfi_expr_rip

# 2. DW_CFA_val_expression for %rip:
#    Store (return_addr ^ 0x55) at 0(%rsp) and zero the normal CFA-8 slot
#    during spin so the unwinder must evaluate the value expression.
.globl cfi_val_expr_rip
.type cfi_val_expr_rip,@function
cfi_val_expr_rip:
	.cfi_startproc
	subq $40, %rsp
	.cfi_def_cfa_offset 48
	movq 40(%rsp), %rax
	xorq $0x55, %rax
	movq %rax, 0(%rsp)
	movq $0, 40(%rsp)
	# DW_CFA_val_expression (0x16), reg=16 (rip), len=6:
	# breg7(0), deref, const1u 0x55, xor
	.cfi_escape 0x16, 0x10, 6, \
		0x77, 0x00, 0x06, 0x08, 0x55, 0x27
	call spin
	movq 0(%rsp), %rdx
	xorq $0x55, %rdx
	movq %rdx, 40(%rsp)
	.cfi_offset %rip, -8
	addq $40, %rsp
	.cfi_def_cfa_offset 8
	ret
	.cfi_endproc
.size cfi_val_expr_rip, .-cfi_val_expr_rip

# 3a. Portable DWARF-5 DW_CFA_val_expression using DW_OP_breg12(0) (0x7c 0x00)
#     to recover caller %rbp while %rbp is zeroed.
.globl cfi_val_expr_reg_outer
.type cfi_val_expr_reg_outer,@function
cfi_val_expr_reg_outer:
	.cfi_startproc
	pushq %rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
	subq $16, %rsp
	call cfi_val_expr_reg
	leave
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_val_expr_reg_outer, .-cfi_val_expr_reg_outer

.globl cfi_val_expr_reg
.type cfi_val_expr_reg,@function
cfi_val_expr_reg:
	.cfi_startproc
	pushq %r12
	.cfi_def_cfa_offset 16
	.cfi_offset %r12, -16
	movq %rbp, %r12
	xorl %ebp, %ebp
	# DW_CFA_val_expression (0x16), reg=6 (rbp), len=2: DW_OP_breg12 +0
	.cfi_escape 0x16, 0x06, 2, 0x7c, 0x00
	call spin
	movq %r12, %rbp
	.cfi_same_value %rbp
	popq %r12
	.cfi_def_cfa_offset 8
	.cfi_restore %r12
	ret
	.cfi_endproc
.size cfi_val_expr_reg, .-cfi_val_expr_reg

# 3b. Consumer-specific DW_CFA_val_expression using DW_OP_reg12 (0x5c, a
#     register location description rather than a value op); libdw accepts it,
#     libunwind rejects it.
.globl cfi_val_expr_reg_opreg_outer
.type cfi_val_expr_reg_opreg_outer,@function
cfi_val_expr_reg_opreg_outer:
	.cfi_startproc
	pushq %rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
	subq $16, %rsp
	call cfi_val_expr_reg_opreg
	leave
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_val_expr_reg_opreg_outer, .-cfi_val_expr_reg_opreg_outer

.globl cfi_val_expr_reg_opreg
.type cfi_val_expr_reg_opreg,@function
cfi_val_expr_reg_opreg:
	.cfi_startproc
	pushq %r12
	.cfi_def_cfa_offset 16
	.cfi_offset %r12, -16
	movq %rbp, %r12
	xorl %ebp, %ebp
	# DW_CFA_val_expression (0x16), reg=6 (rbp), len=1: DW_OP_reg12 (0x5c)
	.cfi_escape 0x16, 0x06, 1, 0x5c
	call spin
	movq %r12, %rbp
	.cfi_same_value %rbp
	popq %r12
	.cfi_def_cfa_offset 8
	.cfi_restore %r12
	ret
	.cfi_endproc
.size cfi_val_expr_reg_opreg, .-cfi_val_expr_reg_opreg

# 4. 3-frame multi-hop DW_CFA_register chain:
#    outer (rbp-based CFA) -> mid (rbp in r12) -> inner (r12 in r13, rip in r14
#    while caller's r14 is saved at CFA-24 and normal RA slot is zeroed) -> spin.
.globl cfi_reg_chain_outer
.type cfi_reg_chain_outer,@function
cfi_reg_chain_outer:
	.cfi_startproc
	pushq %rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
	subq $16, %rsp
	call cfi_reg_chain_mid
	leave
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_reg_chain_outer, .-cfi_reg_chain_outer

.globl cfi_reg_chain_mid
.type cfi_reg_chain_mid,@function
cfi_reg_chain_mid:
	.cfi_startproc
	pushq %r12
	.cfi_def_cfa_offset 16
	.cfi_offset %r12, -16
	movq %rbp, %r12
	.cfi_register %rbp, %r12
	xorl %ebp, %ebp
	call cfi_reg_chain_inner
	movq %r12, %rbp
	.cfi_same_value %rbp
	popq %r12
	.cfi_def_cfa_offset 8
	.cfi_restore %r12
	ret
	.cfi_endproc
.size cfi_reg_chain_mid, .-cfi_reg_chain_mid

.globl cfi_reg_chain_inner
.type cfi_reg_chain_inner,@function
cfi_reg_chain_inner:
	.cfi_startproc
	pushq %r13
	.cfi_def_cfa_offset 16
	.cfi_offset %r13, -16
	pushq %r14
	.cfi_def_cfa_offset 24
	.cfi_offset %r14, -24
	movq %r12, %r13
	.cfi_register %r12, %r13
	xorl %r12d, %r12d
	movq 16(%rsp), %r14
	movq $0, 16(%rsp)
	.cfi_register %rip, %r14
	subq $8, %rsp
	.cfi_def_cfa_offset 32
	call spin
	addq $8, %rsp
	.cfi_def_cfa_offset 24
	movq %r14, 16(%rsp)
	.cfi_offset %rip, -8
	movq %r13, %r12
	.cfi_same_value %r12
	popq %r14
	.cfi_def_cfa_offset 16
	.cfi_restore %r14
	popq %r13
	.cfi_def_cfa_offset 8
	.cfi_restore %r13
	ret
	.cfi_endproc
.size cfi_reg_chain_inner, .-cfi_reg_chain_inner

.section .note.GNU-stack,"",@progbits
