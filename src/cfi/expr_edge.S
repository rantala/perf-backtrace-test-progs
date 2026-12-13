# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Hand-crafted DWARF expression and exotic CFA opcode fixtures.

.section .rodata
.balign 8
cfi_rodata_cfa_off:
	.quad 48

.text

# 1. DW_CFA_def_cfa_expression exercising DW_OP_bra, DW_OP_skip,
#    DW_OP_rot, DW_OP_swap, DW_OP_over, DW_OP_pick, and DW_OP_drop.
.globl cfi_expr_bra
.type cfi_expr_bra,@function
cfi_expr_bra:
	.cfi_startproc
	subq $40, %rsp
	# Computes rsp + 48 while skipping poison opcodes via DW_OP_bra and DW_OP_skip.
	.cfi_escape 0x0f, 0x1c, \
		0x77, 0x00, \
		0x40, 0x48, 0x38, \
		0x17, 0x16, 0x14, 0x13, \
		0x15, 0x02, \
		0x31, \
		0x28, 0x04, 0x00, \
		0x13, 0x08, 0xff, 0x96, \
		0x2f, 0x02, 0x00, \
		0x08, 0x77, \
		0x13, 0x22, 0x22, 0x22
	call spin
	addq $40, %rsp
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_expr_bra, .-cfi_expr_bra

# 2. DW_OP_addr + DW_OP_deref in PIE .debug_frame reading cfi_rodata_cfa_off
#    from .rodata (outside the recorded stack dump, needing PIE load bias).
.globl cfi_expr_addr
.type cfi_expr_addr,@function
cfi_expr_addr:
	subq $40, %rsp
.Laddr_alloc:
	call spin
	addq $40, %rsp
.Laddr_rest:
	ret
.Laddr_end:
.size cfi_expr_addr, .-cfi_expr_addr

# 3. DW_CFA_advance_loc2 (>255-byte gap), DW_CFA_def_cfa_sf,
#    DW_CFA_def_cfa_offset_sf, DW_CFA_GNU_args_size, and
#    DW_CFA_GNU_negative_offset_extended recovering caller's rbp from CFA+8.
.globl cfi_cfa_exotic_outer
.type cfi_cfa_exotic_outer,@function
cfi_cfa_exotic_outer:
	.cfi_startproc
	pushq %rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
	# Place saved rbp at [callee CFA + 8] so callee must recover it with a positive CFA offset.
	pushq %rbp
	pushq $0
	call cfi_cfa_exotic
	addq $16, %rsp
	popq %rbp
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_cfa_exotic_outer, .-cfi_cfa_exotic_outer

.globl cfi_cfa_exotic
.type cfi_cfa_exotic,@function
cfi_cfa_exotic:
	.cfi_startproc
	subq $40, %rsp
	.rept 264
	nop
	.endr
	# DW_CFA_def_cfa_sf reg=7(rsp), sleb128=-6 (-6 * -8 = +48)
	.cfi_escape 0x12, 0x07, 0x7a
	# DW_CFA_def_cfa_offset_sf sleb128=-6 (+48)
	.cfi_escape 0x13, 0x7a
	# DW_CFA_GNU_args_size 16
	.cfi_escape 0x2e, 0x10
	# Clobber rbp so outer cannot unwind unless DW_CFA_GNU_negative_offset_extended(6, 1) restores *(CFA+8).
	xorl %ebp, %ebp
	.cfi_escape 0x2f, 0x06, 0x01
	call spin
	movq 56(%rsp), %rbp
	.cfi_restore %rbp
	addq $40, %rsp
	.cfi_def_cfa_offset 8
	ret
	.cfi_endproc
.size cfi_cfa_exotic, .-cfi_cfa_exotic

.section .debug_frame,"",@progbits
.balign 8
.Ldbg_cie:
	.long .Ldbg_cie_end - .Ldbg_cie_body
.Ldbg_cie_body:
	.long 0xffffffff
	.byte 4
	.asciz ""
	.byte 8
	.byte 0
	.uleb128 1
	.sleb128 -8
	.uleb128 16
	.byte 0x0c, 7, 8
	.byte 0x90, 1
	.balign 8, 0
.Ldbg_cie_end:

	.long .Ldbg_fde_end - .Ldbg_fde_body
.Ldbg_fde_body:
	.long .Ldbg_cie - .debug_frame
	.quad cfi_expr_addr
	.quad .Laddr_end - cfi_expr_addr
	.byte 0x40 + (.Laddr_alloc - cfi_expr_addr)
	# DW_CFA_def_cfa_expression len=13: breg7(0), addr(cfi_rodata_cfa_off), deref, plus
	.byte 0x0f, 13
	.byte 0x77, 0x00
	.byte 0x03
	.quad cfi_rodata_cfa_off
	.byte 0x06
	.byte 0x22
	.byte 0x40 + (.Laddr_rest - .Laddr_alloc)
	.byte 0x0e, 8
	.balign 8, 0
.Ldbg_fde_end:

.section .note.GNU-stack,"",@progbits
