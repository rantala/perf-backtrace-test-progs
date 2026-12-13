# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Shared-library bridge whose .debug_frame FDE uses DW_CFA_set_loc with an
# absolute address after the call site. Without relocating the DW_CFA_set_loc
# operand by the DSO's load bias, the post-call row (CFA = rsp + 8) appears
# below the runtime call-site PC and poisons the unwind.

.text
.p2align 4
.globl setloc_bridge
.type setloc_bridge, @function
setloc_bridge:
.Lsetloc_start:
	subq $40, %rsp
.Lsetloc_alloc:
	# Call the leaf callback passed in %rdi with count in %rsi.
	movq %rdi, %rax
	movq %rsi, %rdi
	call *%rax
	addq $40, %rsp
.Lsetloc_after_call:
	ret
.Lsetloc_end:
.size setloc_bridge, .-setloc_bridge

.section .debug_frame,"",@progbits
.Lcie_start:
	.long .Lcie_end - .Lcie_body
.Lcie_body:
	.long 0xffffffff          # CIE_id
	.byte 1                   # version
	.asciz ""                 # augmentation
	.uleb128 1                # code_alignment_factor
	.sleb128 -8               # data_alignment_factor
	.uleb128 16               # return_address_register (%rip)
	.byte 0x0c, 7, 8          # DW_CFA_def_cfa %rsp, 8
	.byte 0x90, 1             # DW_CFA_offset %rip, -8
	.p2align 3
.Lcie_end:

.Lfde_start:
	.long .Lfde_end - .Lfde_body
.Lfde_body:
	.long .Lcie_start - .debug_frame  # CIE_pointer
	.quad .Lsetloc_start              # initial_location
	.quad .Lsetloc_end - .Lsetloc_start # address_range
	# Advance to .Lsetloc_alloc and set CFA = rsp + 48.
	.byte 0x02                        # DW_CFA_advance_loc1
	.byte .Lsetloc_alloc - .Lsetloc_start
	.byte 0x0e, 48                    # DW_CFA_def_cfa_offset 48
	# Jump to .Lsetloc_after_call using DW_CFA_set_loc (absolute address)
	# and reset CFA = rsp + 8 (matches addq $40, %rsp, wrong at call site).
	.byte 0x01                        # DW_CFA_set_loc
	.quad .Lsetloc_after_call
	.byte 0x0e, 8                     # DW_CFA_def_cfa_offset 8
	.p2align 3
.Lfde_end:

.section .note.GNU-stack,"",@progbits
