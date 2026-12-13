# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Hand-crafted CIE pointer encoding, DW_CFA_restore, and DWARF expression
# limit fixtures.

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

.section .note.GNU-stack,"",@progbits
