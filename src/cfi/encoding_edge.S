# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Hand-crafted CIE pointer encoding, non-default CIE field, DW_CFA_restore,
# and DWARF expression limit fixtures.

.text

# 1. DW_CFA_restore returning %rbp to the compiler CIE's initial (unspecified)
#    rule, which x86-64 ABI unwinders treat as callee-saved same_value
#    (readelf --debug-dump=frames-interp displays unspecified as 'u').
.globl cfi_restore_outer
.type cfi_restore_outer,@function
cfi_restore_outer:
	.cfi_startproc
	pushq %rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
	subq $16, %rsp
	call cfi_restore_inner
	leave
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_restore_outer, .-cfi_restore_outer

.globl cfi_restore_inner
.type cfi_restore_inner,@function
cfi_restore_inner:
	.cfi_startproc
	pushq %rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	xorl %ebp, %ebp
	movq (%rsp), %rbp
	.cfi_restore %rbp
	subq $32, %rsp
	.cfi_def_cfa_offset 48
	call spin
	addq $40, %rsp
	.cfi_def_cfa_offset 8
	ret
	.cfi_endproc
.size cfi_restore_inner, .-cfi_restore_inner

# 2. Bounded backward-branching loop (40 iterations, ~400 steps < 0x1000)
#    computing rsp + 48 and ending at a trailing DW_OP_nop.
.globl cfi_expr_loop_ok
.type cfi_expr_loop_ok,@function
cfi_expr_loop_ok:
	.cfi_startproc
	subq $40, %rsp
	.cfi_escape 0x0f, 24, \
		0x77, 0x00, 0x38, 0x22, 0x08, 40, \
		0x12, 0x28, 0x04, 0x00, \
		0x13, 0x2f, 0x09, 0x00, \
		0x31, 0x1c, 0x16, 0x31, 0x22, 0x16, \
		0x2f, 0xef, 0xff, \
		0x96
	call spin
	addq $40, %rsp
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_expr_loop_ok, .-cfi_expr_loop_ok

# 3. DW_OP_skip jumping to offset == expr_len (one byte past the last opcode).
#    Valid DWARF termination; libdw's bsearch in frame_unwind.c rejects it.
.globl cfi_expr_skip_end
.type cfi_expr_skip_end,@function
cfi_expr_skip_end:
	.cfi_startproc
	subq $40, %rsp
	.cfi_escape 0x0f, 9, \
		0x77, 0x00, 0x08, 48, 0x22, \
		0x2f, 0x01, 0x00, \
		0x96
	call spin
	addq $40, %rsp
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_expr_skip_end, .-cfi_expr_skip_end

# 4. 1200-iteration loop (~6000 steps, above libdw's DWARF_EXPR_STEPS_MAX=0x1000)
#    with a trailing DW_OP_nop.
.globl cfi_expr_steps_over
.type cfi_expr_steps_over,@function
cfi_expr_steps_over:
	.cfi_startproc
	subq $40, %rsp
	.cfi_escape 0x0f, 22, \
		0x77, 0x00, 0x08, 48, 0x22, \
		0x0a, 0xb0, 0x04, \
		0x12, 0x28, 0x04, 0x00, \
		0x13, 0x2f, 0x05, 0x00, \
		0x31, 0x1c, \
		0x2f, 0xf3, 0xff, \
		0x96
	call spin
	addq $40, %rsp
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_expr_steps_over, .-cfi_expr_steps_over

# 5. 70-deep push/pop stack (depth 71: above libunwind's 64-slot limit,
#    below libdw's DWARF_EXPR_STACK_MAX=0x100).
.globl cfi_expr_stack_mid
.type cfi_expr_stack_mid,@function
cfi_expr_stack_mid:
	.cfi_startproc
	subq $40, %rsp
	.cfi_escape 0x0f, 40, \
		0x77, 0x00, 0x08, 48, 0x22, \
		0x08, 70, \
		0x12, 0x28, 0x04, 0x00, \
		0x13, 0x2f, 0x07, 0x00, \
		0x31, 0x1c, 0x30, 0x16, \
		0x2f, 0xf1, 0xff, \
		0x08, 70, \
		0x12, 0x28, 0x04, 0x00, \
		0x13, 0x2f, 0x07, 0x00, \
		0x31, 0x1c, 0x16, 0x13, \
		0x2f, 0xf1, 0xff, \
		0x96
	call spin
	addq $40, %rsp
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_expr_stack_mid, .-cfi_expr_stack_mid

# 6. 260-deep push/pop stack (depth 261: above both unwinders' stack caps,
#    under 0x1000 steps; computes rsp + 48 if stack depth were unbounded).
.globl cfi_expr_stack_over
.type cfi_expr_stack_over,@function
cfi_expr_stack_over:
	.cfi_startproc
	subq $40, %rsp
	.cfi_escape 0x0f, 42, \
		0x77, 0x00, 0x08, 48, 0x22, \
		0x0a, 0x04, 0x01, \
		0x12, 0x28, 0x04, 0x00, \
		0x13, 0x2f, 0x07, 0x00, \
		0x31, 0x1c, 0x30, 0x16, \
		0x2f, 0xf1, 0xff, \
		0x0a, 0x04, 0x01, \
		0x12, 0x28, 0x04, 0x00, \
		0x13, 0x2f, 0x07, 0x00, \
		0x31, 0x1c, 0x16, 0x13, \
		0x2f, 0xf1, 0xff, \
		0x96
	call spin
	addq $40, %rsp
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_expr_stack_over, .-cfi_expr_stack_over

# 7-10. Functions covered only by custom .debug_frame CIE/FDE records below.
.globl cfi_eh_aug
.type cfi_eh_aug,@function
cfi_eh_aug:
	subq $40, %rsp
.Leh_alloc:
	call spin
	addq $40, %rsp
.Leh_rest:
	ret
.Leh_end:
.size cfi_eh_aug, .-cfi_eh_aug

.globl cfi_zpr_uleb
.type cfi_zpr_uleb,@function
cfi_zpr_uleb:
	subq $40, %rsp
.Lzpr_alloc:
	call spin
	addq $40, %rsp
.Lzpr_rest:
	ret
.Lzpr_end:
.size cfi_zpr_uleb, .-cfi_zpr_uleb

.globl cfi_sdata2
.type cfi_sdata2,@function
cfi_sdata2:
	subq $40, %rsp
.Ls2_alloc:
	call spin
	addq $40, %rsp
.Ls2_rest:
	ret
.Ls2_end:
.size cfi_sdata2, .-cfi_sdata2

.globl cfi_aligned
.type cfi_aligned,@function
cfi_aligned:
	subq $40, %rsp
.Lal_alloc:
	call spin
	addq $40, %rsp
.Lal_rest:
	ret
.Lal_end:
.size cfi_aligned, .-cfi_aligned

# 11. DW_OP_mod on the generic (unsigned) type, as libgcc evaluates it:
#     (2^64 - 4) mod 52 = 12, and rsp + 12 + 36 = rsp + 48. A signed modulus
#     yields -4 and a CFA of rsp + 32.
.globl cfi_expr_mod
.type cfi_expr_mod,@function
cfi_expr_mod:
	.cfi_startproc
	subq $40, %rsp
	# DW_CFA_def_cfa_expression: breg7(rsp) 0; const1s -4; const1u 52; mod;
	# plus_uconst 36; plus
	.cfi_escape 0x0f, 10, \
		0x77, 0x00, 0x09, 0xfc, 0x08, 52, 0x1d, 0x23, 36, 0x22
	call spin
	addq $40, %rsp
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_expr_mod, .-cfi_expr_mod

# 19. Unaligned return-address slot in the stack dump: copy %rip to 1(%rsp)
#     and zero 40(%rsp), describing %rip with DW_CFA_expression(breg7 + 1).
#     Reading that 8-byte word triggers UBSan on direct casts into stack->data.
.globl cfi_unaligned_cfa
.type cfi_unaligned_cfa,@function
cfi_unaligned_cfa:
	.cfi_startproc
	subq $40, %rsp
	.cfi_def_cfa_offset 48
	movq 40(%rsp), %rax
	movq %rax, 1(%rsp)
	movq $0, 40(%rsp)
	.cfi_escape 0x10, 16, 2, 0x77, 1
	call spin
	movq 1(%rsp), %rdx
	movq %rdx, 40(%rsp)
	.cfi_offset %rip, -8
	addq $40, %rsp
	.cfi_def_cfa_offset 8
	ret
	.cfi_endproc
.size cfi_unaligned_cfa, .-cfi_unaligned_cfa

# 12-13. Invalid CFA expressions dividing by zero: rsp + 48 / 0 with DW_OP_div
#     and rsp + 48 mod 0 with DW_OP_mod. An unwinder must reject the rule and
#     stop after this frame instead of trapping or inventing a CFA.
.globl cfi_expr_div_zero
.type cfi_expr_div_zero,@function
cfi_expr_div_zero:
	.cfi_startproc
	subq $40, %rsp
	# DW_CFA_def_cfa_expression: breg7(rsp) 0; const1u 48; lit0; div; plus
	.cfi_escape 0x0f, 7, 0x77, 0x00, 0x08, 48, 0x30, 0x1b, 0x22
	call spin
	addq $40, %rsp
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_expr_div_zero, .-cfi_expr_div_zero

.globl cfi_expr_mod_zero
.type cfi_expr_mod_zero,@function
cfi_expr_mod_zero:
	.cfi_startproc
	subq $40, %rsp
	# DW_CFA_def_cfa_expression: breg7(rsp) 0; const1u 48; lit0; mod; plus
	.cfi_escape 0x0f, 7, 0x77, 0x00, 0x08, 48, 0x30, 0x1d, 0x22
	call spin
	addq $40, %rsp
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_expr_mod_zero, .-cfi_expr_mod_zero

# 14-16. Functions covered only by the hand-crafted .eh_frame records at the
#     end of this file. Instruction sizes are fixed so that the FDEs can use
#     the offsets directly.
#
# 14. CIE code_alignment_factor 4: both advance_loc deltas are scaled by 4.
#     An unwinder that ignores the factor applies the rsp+8 row during spin.
.p2align 4
.globl cfi_code_align
.type cfi_code_align,@function
cfi_code_align:
	subq $40, %rsp			# 4 bytes
.Lca_alloc:
	call spin			# 5 bytes
	nop				# pad to a multiple of 4
	nop
	nop
	addq $40, %rsp
.Lca_rest:
	ret
.Lca_end:
.size cfi_code_align, .-cfi_code_align

# 15. CIE return_address_register 11 (%r11) instead of 16 (%rip). The return
#     address rule is DW_CFA_offset r11, and the CIE says nothing about %rip.
.p2align 4
.globl cfi_ra_column
.type cfi_ra_column,@function
cfi_ra_column:
	subq $40, %rsp
.Lrc_alloc:
	call spin
	addq $40, %rsp
.Lrc_rest:
	ret
.Lrc_end:
.size cfi_ra_column, .-cfi_ra_column

# 16. CIE data_alignment_factor +8. Saved slots below the CFA then need
#     negative factored offsets, which only DW_CFA_offset_extended_sf can
#     encode, and DW_CFA_def_cfa_offset_sf is scaled by +8. The inner function
#     clears %rbp, so its caller's rbp-based CFA depends on the saved slot.
.globl cfi_data_align_outer
.type cfi_data_align_outer,@function
cfi_data_align_outer:
	.cfi_startproc
	pushq %rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
	subq $16, %rsp
	call cfi_data_align_inner
	leave
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_data_align_outer, .-cfi_data_align_outer

.p2align 4
.globl cfi_data_align_inner
.type cfi_data_align_inner,@function
cfi_data_align_inner:
	pushq %rbp
.Lda_push:
	xorl %ebp, %ebp
	subq $32, %rsp
.Lda_alloc:
	call spin
	addq $32, %rsp
.Lda_free:
	popq %rbp
.Lda_pop:
	ret
.Lda_end:
.size cfi_data_align_inner, .-cfi_data_align_inner

# 17. CIE version 3 in .eh_frame. Its return_address_register is a ULEB128,
#     written here as the two-byte padded form 0x90 0x00 (16, %rip). A reader
#     that takes one byte for version 3 gets register 144.
.p2align 4
.globl cfi_cie_v3
.type cfi_cie_v3,@function
cfi_cie_v3:
	subq $40, %rsp
.Lv3_alloc:
	call spin
	addq $40, %rsp
.Lv3_rest:
	ret
.Lv3_end:
.size cfi_cie_v3, .-cfi_cie_v3

# 18. DW_CFA_offset_extended, DW_CFA_restore_extended and DW_CFA_advance_loc4.
#     The CIE has no rule for %rip; the FDE gives it with
#     DW_CFA_offset_extended. The inner function saves %rbp, overwrites the
#     saved slot and then marks %rbp restored with DW_CFA_restore_extended
#     before calling spin. The outer function's rbp-based CFA is right only
#     when an unwinder applies the restore.
.globl cfi_extended_outer
.type cfi_extended_outer,@function
cfi_extended_outer:
	.cfi_startproc
	pushq %rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
	subq $16, %rsp
	call cfi_extended_inner
	leave
	.cfi_def_cfa %rsp, 8
	ret
	.cfi_endproc
.size cfi_extended_outer, .-cfi_extended_outer

.p2align 4
.globl cfi_extended_inner
.type cfi_extended_inner,@function
cfi_extended_inner:
	pushq %rbp
.Lex_push:
	subq $32, %rsp
.Lex_alloc:
	movq $0, 32(%rsp)
.Lex_clear:
	call spin
	movq %rbp, 32(%rsp)
	addq $32, %rsp
.Lex_free:
	popq %rbp
.Lex_pop:
	ret
.Lex_end:
.size cfi_extended_inner, .-cfi_extended_inner

.section .debug_frame,"",@progbits
.balign 8

# 7. Legacy g++ v2 "eh" CIE augmentation (no 'z', pointer follows augmentation).
.Leh_cie:
	.long .Leh_cie_end - .Leh_cie_body
.Leh_cie_body:
	.long 0xffffffff
	.byte 1
	.asciz "eh"
	.quad 0
	.uleb128 1
	.sleb128 -8
	.byte 16
	.byte 0x0c, 7, 8
	.byte 0x90, 1
	.balign 8, 0
.Leh_cie_end:

	.long .Leh_fde_end - .Leh_fde_body
.Leh_fde_body:
	.long .Leh_cie - .debug_frame
	.quad cfi_eh_aug
	.quad .Leh_end - cfi_eh_aug
	.byte 0x40 + (.Leh_alloc - cfi_eh_aug)
	.byte 0x0e, 48
	.byte 0x40 + (.Leh_rest - .Leh_alloc)
	.byte 0x0e, 8
	.balign 8, 0
.Leh_fde_end:

# 8. "zPR" CIE with DW_EH_PE_uleb128 personality (exposes inverted continuation
#    bit check in elfutils encoded_value_size).
.Lzpr_cie:
	.long .Lzpr_cie_end - .Lzpr_cie_body
.Lzpr_cie_body:
	.long 0xffffffff
	.byte 1
	.asciz "zPR"
	.uleb128 1
	.sleb128 -8
	.byte 16
	.uleb128 3
	.byte 0x01		# DW_EH_PE_uleb128
	.uleb128 0
	.byte 0x00		# DW_EH_PE_absptr
	.byte 0x0c, 7, 8
	.byte 0x90, 1
	.balign 8, 0
.Lzpr_cie_end:

	.long .Lzpr_fde_end - .Lzpr_fde_body
.Lzpr_fde_body:
	.long .Lzpr_cie - .debug_frame
	.quad cfi_zpr_uleb
	.quad .Lzpr_end - cfi_zpr_uleb
	.uleb128 0
	.byte 0x40 + (.Lzpr_alloc - cfi_zpr_uleb)
	.byte 0x0e, 48
	.byte 0x40 + (.Lzpr_rest - .Lzpr_alloc)
	.byte 0x0e, 8
	.balign 8, 0
.Lzpr_fde_end:

# 9. "zR" CIE with DW_EH_PE_sdata2 (16-bit signed FDE initial_location/range).
.Ls2_cie:
	.long .Ls2_cie_end - .Ls2_cie_body
.Ls2_cie_body:
	.long 0xffffffff
	.byte 1
	.asciz "zR"
	.uleb128 1
	.sleb128 -8
	.byte 16
	.uleb128 1
	.byte 0x0a		# DW_EH_PE_sdata2
	.byte 0x0c, 7, 8
	.byte 0x90, 1
	.balign 8, 0
.Ls2_cie_end:

	.long .Ls2_fde_end - .Ls2_fde_body
.Ls2_fde_body:
	.long .Ls2_cie - .debug_frame
	.short cfi_sdata2
	.short .Ls2_end - cfi_sdata2
	.uleb128 0
	.byte 0x40 + (.Ls2_alloc - cfi_sdata2)
	.byte 0x0e, 48
	.byte 0x40 + (.Ls2_rest - .Ls2_alloc)
	.byte 0x0e, 8
	.balign 8, 0
.Ls2_fde_end:

# 10. "zR" CIE with DW_EH_PE_aligned | DW_EH_PE_absptr (0x50).
#     Total CIE size is 28 bytes (4 mod 8) so the FDE starts at 4 mod 8 and
#     its initial_location requires 4 bytes of alignment padding.
.Lal_cie:
	.long .Lal_cie_end - .Lal_cie_body
.Lal_cie_body:
	.long 0xffffffff
	.byte 1
	.asciz "zR"
	.uleb128 1
	.sleb128 -8
	.byte 16
	.uleb128 1
	.byte 0x50		# DW_EH_PE_aligned | DW_EH_PE_absptr
	.byte 0x0c, 7, 8
	.byte 0x90, 1
	.zero 6			# 18 + 6 = 24 body bytes + 4 len = 28 (4 mod 8)
.Lal_cie_end:

	.long .Lal_fde_end - .Lal_fde_body
.Lal_fde_body:
	.long .Lal_cie - .debug_frame
	.long 0			# 4-byte pad from 4 mod 8 to 8-byte boundary
	.quad cfi_aligned
	.quad .Lal_end - cfi_aligned
	.uleb128 0
	.byte 0x40 + (.Lal_alloc - cfi_aligned)
	.byte 0x0e, 48
	.byte 0x40 + (.Lal_rest - .Lal_alloc)
	.byte 0x0e, 8
	.balign 8, 0
.Lal_fde_end:

.section .eh_frame,"a",@unwind

# 14. code_alignment_factor 4.
.Lca_cie:
	.long .Lca_cie_end - .Lca_cie_body
.Lca_cie_body:
	.long 0			# CIE_id
	.byte 1			# version
	.asciz "zR"
	.uleb128 4		# code_alignment_factor
	.sleb128 -8		# data_alignment_factor
	.byte 16		# return_address_register (%rip)
	.uleb128 1
	.byte 0x1b		# DW_EH_PE_pcrel | DW_EH_PE_sdata4
	.byte 0x0c, 7, 8	# DW_CFA_def_cfa %rsp, 8
	.byte 0x90, 1		# DW_CFA_offset %rip, -8
	.p2align 3
.Lca_cie_end:

	.long .Lca_fde_end - .Lca_fde_body
.Lca_fde_body:
	.long . - .Lca_cie
	.long cfi_code_align - .
	.long .Lca_end - cfi_code_align
	.uleb128 0
	.byte 0x40 + (.Lca_alloc - cfi_code_align) / 4	# advance_loc 1 (4 bytes)
	.byte 0x0e, 48
	.byte 0x40 + (.Lca_rest - .Lca_alloc) / 4	# advance_loc 3 (12 bytes)
	.byte 0x0e, 8
	.p2align 3
.Lca_fde_end:

# 15. return_address_register 11.
.Lrc_cie:
	.long .Lrc_cie_end - .Lrc_cie_body
.Lrc_cie_body:
	.long 0
	.byte 1
	.asciz "zR"
	.uleb128 1
	.sleb128 -8
	.byte 11		# return_address_register (%r11)
	.uleb128 1
	.byte 0x1b
	.byte 0x0c, 7, 8	# DW_CFA_def_cfa %rsp, 8
	.byte 0x8b, 1		# DW_CFA_offset %r11, -8
	.p2align 3
.Lrc_cie_end:

	.long .Lrc_fde_end - .Lrc_fde_body
.Lrc_fde_body:
	.long . - .Lrc_cie
	.long cfi_ra_column - .
	.long .Lrc_end - cfi_ra_column
	.uleb128 0
	.byte 0x40 + (.Lrc_alloc - cfi_ra_column)
	.byte 0x0e, 48
	.byte 0x40 + (.Lrc_rest - .Lrc_alloc)
	.byte 0x0e, 8
	.p2align 3
.Lrc_fde_end:

# 16. data_alignment_factor +8.
.Lda_cie:
	.long .Lda_cie_end - .Lda_cie_body
.Lda_cie_body:
	.long 0
	.byte 1
	.asciz "zR"
	.uleb128 1
	.sleb128 8		# data_alignment_factor +8
	.byte 16
	.uleb128 1
	.byte 0x1b
	.byte 0x0c, 7, 8	# DW_CFA_def_cfa %rsp, 8
	.byte 0x11, 16, 0x7f	# DW_CFA_offset_extended_sf %rip, -1 (-8)
	.p2align 3
.Lda_cie_end:

	.long .Lda_fde_end - .Lda_fde_body
.Lda_fde_body:
	.long . - .Lda_cie
	.long cfi_data_align_inner - .
	.long .Lda_end - cfi_data_align_inner
	.uleb128 0
	.byte 0x40 + (.Lda_push - cfi_data_align_inner)
	.byte 0x13, 2		# DW_CFA_def_cfa_offset_sf 2 (16)
	.byte 0x11, 6, 0x7e	# DW_CFA_offset_extended_sf %rbp, -2 (-16)
	.byte 0x40 + (.Lda_alloc - .Lda_push)
	.byte 0x13, 6		# DW_CFA_def_cfa_offset_sf 6 (48)
	.byte 0x40 + (.Lda_free - .Lda_alloc)
	.byte 0x13, 2		# DW_CFA_def_cfa_offset_sf 2 (16)
	.byte 0x40 + (.Lda_pop - .Lda_free)
	.byte 0x13, 1		# DW_CFA_def_cfa_offset_sf 1 (8)
	.byte 0xc6		# DW_CFA_restore %rbp
	.p2align 3
.Lda_fde_end:

# 17. CIE version 3 with a padded ULEB128 return_address_register.
.Lv3_cie:
	.long .Lv3_cie_end - .Lv3_cie_body
.Lv3_cie_body:
	.long 0
	.byte 3			# version
	.asciz "zR"
	.uleb128 1
	.sleb128 -8
	.byte 0x90, 0x00	# return_address_register 16, padded ULEB128
	.uleb128 1
	.byte 0x1b
	.byte 0x0c, 7, 8	# DW_CFA_def_cfa %rsp, 8
	.byte 0x90, 1		# DW_CFA_offset %rip, -8
	.p2align 3
.Lv3_cie_end:

	.long .Lv3_fde_end - .Lv3_fde_body
.Lv3_fde_body:
	.long . - .Lv3_cie
	.long cfi_cie_v3 - .
	.long .Lv3_end - cfi_cie_v3
	.uleb128 0
	.byte 0x40 + (.Lv3_alloc - cfi_cie_v3)
	.byte 0x0e, 48
	.byte 0x40 + (.Lv3_rest - .Lv3_alloc)
	.byte 0x0e, 8
	.p2align 3
.Lv3_fde_end:

# 18. Extended opcodes. The CIE leaves %rip without a rule. The advances are
#     string bytes because gas shrinks DW_CFA_advance_loc4 opcodes that it
#     sees as .byte and .long data in .eh_frame.
.if (.Lex_push - cfi_extended_inner) != 1 || (.Lex_alloc - .Lex_push) != 4 \
	|| (.Lex_clear - .Lex_alloc) != 9 || (.Lex_free - .Lex_clear) != 14 \
	|| (.Lex_pop - .Lex_free) != 1
.error "cfi_extended_inner instruction sizes changed"
.endif
.Lex_cie:
	.long .Lex_cie_end - .Lex_cie_body
.Lex_cie_body:
	.long 0
	.byte 1
	.asciz "zR"
	.uleb128 1
	.sleb128 -8
	.byte 16
	.uleb128 1
	.byte 0x1b
	.byte 0x0c, 7, 8	# DW_CFA_def_cfa %rsp, 8
	.p2align 3
.Lex_cie_end:

	.long .Lex_fde_end - .Lex_fde_body
.Lex_fde_body:
	.long . - .Lex_cie
	.long cfi_extended_inner - .
	.long .Lex_end - cfi_extended_inner
	.uleb128 0
	.byte 0x05, 16, 1	# DW_CFA_offset_extended %rip, 1 (-8)
	.ascii "\4\1\0\0\0"	# DW_CFA_advance_loc4 1 (pushq %rbp)
	.byte 0x0e, 16		# DW_CFA_def_cfa_offset 16
	.byte 0x05, 6, 2	# DW_CFA_offset_extended %rbp, 2 (-16)
	.ascii "\4\4\0\0\0"	# advance_loc4 4 (subq $32, %rsp)
	.byte 0x0e, 48
	.ascii "\4\11\0\0\0"	# advance_loc4 9 (movq $0, 32(%rsp))
	.byte 0x06, 6		# DW_CFA_restore_extended %rbp
	.ascii "\4\16\0\0\0"	# advance_loc4 14 (call, movq, addq)
	.byte 0x0e, 16
	.ascii "\4\1\0\0\0"	# advance_loc4 1 (popq %rbp)
	.byte 0x0e, 8
	.p2align 3
.Lex_fde_end:

.section .note.GNU-stack,"",@progbits
