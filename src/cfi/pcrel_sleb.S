// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Identical frames with separate v1 "zR" CIEs so the linker does not merge
 * either CIE with the default CIE or with each other. tools/patch_pcrel_sleb.py
 * re-encodes pcrel_sleb_frame's CIE/FDE from DW_EH_PE_pcrel|DW_EH_PE_sdata4
 * (0x1b) to DW_EH_PE_pcrel|DW_EH_PE_sleb128 (0x19) in place.
 */
.text
.p2align 4
.globl pcrel_sleb_frame
.type pcrel_sleb_frame,@function
pcrel_sleb_frame:
	subq $40, %rsp
.Lsleb_alloc:
	call spin
	addq $40, %rsp
.Lsleb_rest:
	ret
.Lsleb_end:
.size pcrel_sleb_frame, .-pcrel_sleb_frame

.p2align 4
.globl pcrel_sdata4_frame
.type pcrel_sdata4_frame,@function
pcrel_sdata4_frame:
	subq $40, %rsp
.Lsd4_alloc:
	call spin
	addq $40, %rsp
.Lsd4_rest:
	ret
.Lsd4_end:
.size pcrel_sdata4_frame, .-pcrel_sdata4_frame

.section .eh_frame,"a",@unwind
.Lsleb_cie:
	.long .Lsleb_cie_end - .Lsleb_cie_body
.Lsleb_cie_body:
	.long 0
	.byte 1
	.asciz "zR"
	.uleb128 1
	.sleb128 -8
	.byte 16
	.uleb128 1
	.byte 0x1b		/* patched to 0x19 (pcrel|sleb128) */
	.byte 0x0c, 7, 8
	.byte 0x90, 1
	.byte 0x08, 15		/* DW_CFA_same_value r15: keep CIE distinct */
	.p2align 3
.Lsleb_cie_end:

	.long .Lsleb_fde_end - .Lsleb_fde_body
.Lsleb_fde_body:
	.long . - .Lsleb_cie
	.long pcrel_sleb_frame - .
	.long .Lsleb_end - pcrel_sleb_frame
	.uleb128 0
	.byte 0x40 + (.Lsleb_alloc - pcrel_sleb_frame)
	.byte 0x0e, 48
	.byte 0x40 + (.Lsleb_rest - .Lsleb_alloc)
	.byte 0x0e, 8
	.p2align 3
.Lsleb_fde_end:

.Lsd4_cie:
	.long .Lsd4_cie_end - .Lsd4_cie_body
.Lsd4_cie_body:
	.long 0
	.byte 1
	.asciz "zR"
	.uleb128 1
	.sleb128 -8
	.byte 16
	.uleb128 1
	.byte 0x1b		/* control: pcrel|sdata4 */
	.byte 0x0c, 7, 8
	.byte 0x90, 1
	.byte 0x08, 14		/* DW_CFA_same_value r14: keep CIE distinct */
	.p2align 3
.Lsd4_cie_end:

	.long .Lsd4_fde_end - .Lsd4_fde_body
.Lsd4_fde_body:
	.long . - .Lsd4_cie
	.long pcrel_sdata4_frame - .
	.long .Lsd4_end - pcrel_sdata4_frame
	.uleb128 0
	.byte 0x40 + (.Lsd4_alloc - pcrel_sdata4_frame)
	.byte 0x0e, 48
	.byte 0x40 + (.Lsd4_rest - .Lsd4_alloc)
	.byte 0x0e, 8
	.p2align 3
.Lsd4_fde_end:

.section .note.GNU-stack,"",@progbits
