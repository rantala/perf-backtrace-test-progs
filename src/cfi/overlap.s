# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# The long FDE covers the entire frame. The short FDE starts at bridge
# or, with NESTED=1, covers just the middle loop. It ends at fde_tail.
# NESTED=0 keeps the middle loop but omits the short FDE.
.text
.globl bridge
.type bridge,@function
bridge:
	subq $40, %rsp
.Lallocated:
	movq $0, (%rsp)
	movq %rdi, %rcx
.ifdef NESTED
	movq %rdi, %rdx
	cmpl $0, fde_tail_only(%rip)
	jne fde_tail
.endif
.size bridge, .-bridge

.type fde_prefix,@function
fde_prefix:
	decq %rcx
	jnz fde_prefix
.size fde_prefix, .-fde_prefix

.ifdef NESTED
.type fde_inner,@function
fde_inner:
	decq %rdx
	jnz fde_inner
.size fde_inner, .-fde_inner
.endif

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

.macro bridge_fde start, end, restore=0
	.long 2f - 1f
1:	.long . - .Lcie
	.long \start - .
	.long \end - \start
	.uleb128 0		# no FDE augmentation
	.ifc \start,bridge
	.byte 0x40 + (.Lallocated - bridge)
	.endif
	.byte 0x0e, 48		# DW_CFA_def_cfa_offset
	.if \restore
	.byte 0x40 + (.Lrestored - .Lallocated)
	.byte 0x0e, 8
	.endif
	.balign 4, 0
2:
.endm
.ifdef OUTER_FIRST
bridge_fde bridge, .Lend, 1
.ifdef NESTED
.if NESTED
bridge_fde fde_inner, fde_tail
.endif
.endif
.else
.ifdef NESTED
.if NESTED
bridge_fde fde_inner, fde_tail
.endif
.else
bridge_fde bridge, fde_tail
.endif
bridge_fde bridge, .Lend, 1
.endif

.section .note.GNU-stack,"",@progbits
