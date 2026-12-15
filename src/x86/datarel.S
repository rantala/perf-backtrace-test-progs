# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# i386 FDEs whose initial_location is DW_EH_PE_datarel | DW_EH_PE_sdata4
# (relative to the GOT, the data base libgcc uses on i386: DT_PLTGOT) or, in
# the identical control function, DW_EH_PE_pcrel | DW_EH_PE_sdata4. The two
# functions have no other CFI.

.text
.p2align 4
.globl datarel_frame
.type datarel_frame, @function
datarel_frame:
	subl $28, %esp
.Ldr_alloc:
	movl 32(%esp), %eax
	movl %eax, (%esp)
	call spin
	addl $28, %esp
.Ldr_rest:
	ret
.Ldr_end:
.size datarel_frame, .-datarel_frame

.p2align 4
.globl pcrel_frame
.type pcrel_frame, @function
pcrel_frame:
	subl $28, %esp
.Lpc_alloc:
	movl 32(%esp), %eax
	movl %eax, (%esp)
	call spin
	addl $28, %esp
.Lpc_rest:
	ret
.Lpc_end:
.size pcrel_frame, .-pcrel_frame

.section .eh_frame,"a",@progbits
.Ldr_cie:
	.long .Ldr_cie_end - .Ldr_cie_body
.Ldr_cie_body:
	.long 0			# CIE_id
	.byte 1			# version
	.asciz "zR"
	.uleb128 1		# code_alignment_factor
	.sleb128 -4		# data_alignment_factor
	.byte 8			# return_address_register (%eip)
	.uleb128 1
	.byte 0x3b		# DW_EH_PE_datarel | DW_EH_PE_sdata4
	.byte 0x0c, 4, 4	# DW_CFA_def_cfa %esp, 4
	.byte 0x88, 1		# DW_CFA_offset %eip, -4
	.p2align 2
.Ldr_cie_end:

	.long .Ldr_fde_end - .Ldr_fde_body
.Ldr_fde_body:
	.long . - .Ldr_cie
	.long datarel_frame@GOTOFF	# datarel: datarel_frame - GOT
	.long .Ldr_end - datarel_frame
	.uleb128 0
	.byte 0x40 + (.Ldr_alloc - datarel_frame)
	.byte 0x0e, 32		# DW_CFA_def_cfa_offset 32
	.byte 0x40 + (.Ldr_rest - .Ldr_alloc)
	.byte 0x0e, 4		# DW_CFA_def_cfa_offset 4
	.p2align 2
.Ldr_fde_end:

.Lpc_cie:
	.long .Lpc_cie_end - .Lpc_cie_body
.Lpc_cie_body:
	.long 0
	.byte 1
	.asciz "zR"
	.uleb128 1
	.sleb128 -4
	.byte 8
	.uleb128 1
	.byte 0x1b		# DW_EH_PE_pcrel | DW_EH_PE_sdata4
	.byte 0x0c, 4, 4
	.byte 0x88, 1
	.p2align 2
.Lpc_cie_end:

	.long .Lpc_fde_end - .Lpc_fde_body
.Lpc_fde_body:
	.long . - .Lpc_cie
	.long pcrel_frame - .
	.long .Lpc_end - pcrel_frame
	.uleb128 0
	.byte 0x40 + (.Lpc_alloc - pcrel_frame)
	.byte 0x0e, 32
	.byte 0x40 + (.Lpc_rest - .Lpc_alloc)
	.byte 0x0e, 4
	.p2align 2
.Lpc_fde_end:

.section .note.GNU-stack,"",@progbits
