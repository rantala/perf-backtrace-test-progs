# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Hand-crafted .eh_frame CIE with sized 'z' augmentation carrying two trailing
# bytes (0x07, 0x03 = DW_CFA_undefined %rbx) inside the declared augmentation
# length. Consumers that honor the 'z' length skip those bytes and leave %rbx
# intact for sized_aug_outer; consumers that start CFI right after 'R' execute
# DW_CFA_undefined %rbx and lose main.

.text
.p2align 4
.globl sized_aug_outer
.type sized_aug_outer, @function
sized_aug_outer:
.cfi_startproc
	pushq %rbx
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbx, 0
	movq %rsp, %rbx
	.cfi_def_cfa %rbx, 16
	call sized_aug_inner
	popq %rbx
	.cfi_def_cfa %rsp, 8
	.cfi_restore %rbx
	ret
.cfi_endproc
.size sized_aug_outer, .-sized_aug_outer

.p2align 4
.type sized_aug_inner, @function
sized_aug_inner:
.Laug_start:
	subq $8, %rsp
.Laug_alloc:
	call spin
	addq $8, %rsp
.Laug_free:
	ret
.Laug_end:
.size sized_aug_inner, .-sized_aug_inner

.section .eh_frame,"a",@unwind
.Laug_cie_start:
	.long .Laug_cie_end - .Laug_cie_body
.Laug_cie_body:
	.long 0                   # CIE_id (0 in .eh_frame)
	.byte 1                   # version
	.asciz "zR"               # sized augmentation + FDE pointer encoding
	.uleb128 1                # code_alignment_factor
	.sleb128 -8               # data_alignment_factor
	.uleb128 16               # return_address_register (%rip)
	.uleb128 3                # augmentation data length = 3 (1 for R + 2 extra)
	.byte 0x1b                # R: DW_EH_PE_pcrel | DW_EH_PE_sdata4
	.byte 0x07, 0x03          # trailing payload inside 'z' length: DW_CFA_undefined %rbx
	.byte 0x0c, 7, 8          # DW_CFA_def_cfa %rsp, 8
	.byte 0x90, 1             # DW_CFA_offset %rip, -8
	.p2align 3
.Laug_cie_end:

.Laug_fde_start:
	.long .Laug_fde_end - .Laug_fde_body
.Laug_fde_body:
	.long . - .Laug_cie_start # CIE_pointer (PC-relative backward offset)
	.long .Laug_start - .     # initial_location (pcrel sdata4)
	.long .Laug_end - .Laug_start
	.uleb128 0                # FDE augmentation data length
	.byte 0x02                # DW_CFA_advance_loc1
	.byte .Laug_alloc - .Laug_start
	.byte 0x0e, 16            # DW_CFA_def_cfa_offset 16
	.byte 0x02                # DW_CFA_advance_loc1
	.byte .Laug_free - .Laug_alloc
	.byte 0x0e, 8             # DW_CFA_def_cfa_offset 8
	.p2align 3
.Laug_fde_end:

.section .note.GNU-stack,"",@progbits
