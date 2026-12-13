# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Unindexed .eh_frame with a zero-length FDE (simulating discarded-section
# residue) immediately preceding the live FDE for bridge.

.text
.globl bridge
.type bridge,@function
bridge:
	subq $40, %rsp
.Lalloc:
	call leaf
	addq $40, %rsp
.Lrest:
	ret
.Lend:
.size bridge, .-bridge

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

# Zero-range FDE (start == end) before the live FDE.
	.long 2f - 1f
1:	.long . - .Lcie
	.long bridge - .
	.long 0
	.uleb128 0
	.balign 4, 0
2:

# Live FDE covering bridge.
	.long 4f - 3f
3:	.long . - .Lcie
	.long bridge - .
	.long .Lend - bridge
	.uleb128 0
	.byte 0x40 + (.Lalloc - bridge)
	.byte 0x0e, 48
	.byte 0x40 + (.Lrest - .Lalloc)
	.byte 0x0e, 8
	.balign 4, 0
4:

.section .note.GNU-stack,"",@progbits
