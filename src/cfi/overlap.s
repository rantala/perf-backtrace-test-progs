# SPDX-License-Identifier: MIT
# Two FDEs describe the same frame and begin at bridge. The short FDE
# ends before the second loop. Distinct symbols label the sampled IPs.
.text
.globl bridge
.type bridge,@function
bridge:
	subq $40, %rsp
.Lallocated:
	movq $0, (%rsp)
	movq %rdi, %rcx
.size bridge, .-bridge

.type fde_prefix,@function
fde_prefix:
	decq %rcx
	jnz fde_prefix
.size fde_prefix, .-fde_prefix

.type fde_tail,@function
fde_tail:
	decq %rdi
	jnz fde_tail
.size fde_tail, .-fde_tail
	xorl %eax, %eax
	addq $40, %rsp
.Lrestored:
	ret
.Lend:

# lld keeps the first FDE for a given start PC in .eh_frame_hdr.
.section .eh_frame,"a",@progbits
.balign 8
.Lcie:
	.long .Lcie_end - .Lcie_body
.Lcie_body:
	.long 0
	.byte 1
	.asciz "zR"
	.uleb128 1
	.sleb128 -8
	.byte 16		# return address register (rip)
	.uleb128 1
	.byte 0x1b		# pcrel | sdata4
	.byte 0x0c, 7, 8	# DW_CFA_def_cfa rsp, 8
	.byte 0x90, 1		# DW_CFA_offset rip, -8
	.balign 4, 0
.Lcie_end:

.macro bridge_fde end, restore=0
	.long 2f - 1f
1:	.long . - .Lcie
	.long bridge - .
	.long \end - bridge
	.uleb128 0		# no FDE augmentation
	.byte 0x40 + (.Lallocated - bridge)
	.byte 0x0e, 48		# DW_CFA_def_cfa_offset
	.if \restore
	.byte 0x40 + (.Lrestored - .Lallocated)
	.byte 0x0e, 8
	.endif
	.balign 4, 0
2:
.endm
bridge_fde fde_tail
bridge_fde .Lend, 1

.section .note.GNU-stack,"",@progbits
