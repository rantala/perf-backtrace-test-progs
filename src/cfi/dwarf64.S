# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# 64-bit DWARF v4 .debug_frame CIE (0xffffffff escape + 8-byte length +
# 0xffffffffffffffff CIE ID) and FDE covering bridge, with no .eh_frame
# entry for bridge.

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

.section .debug_frame,"",@progbits
.balign 8
.Lcie64:
	.long 0xffffffff
	.quad .Lcie64_end - .Lcie64_body
.Lcie64_body:
	.quad 0xffffffffffffffff
	.byte 4			# CIE version 4
	.asciz ""
	.byte 8			# address_size
	.byte 0			# segment_selector_size
	.uleb128 1		# code_alignment_factor
	.sleb128 -8		# data_alignment_factor
	.uleb128 16		# return_address_register (rip)
	.byte 0x0c, 7, 8	# DW_CFA_def_cfa rsp, 8
	.byte 0x90, 1		# DW_CFA_offset rip, -8
	.balign 8, 0
.Lcie64_end:

	.long 0xffffffff
	.quad .Lfde64_end - .Lfde64_body
.Lfde64_body:
	.quad .Lcie64 - .debug_frame
	.quad bridge
	.quad .Lend - bridge
	.byte 0x40 + (.Lalloc - bridge)
	.byte 0x0e, 48
	.byte 0x40 + (.Lrest - .Lalloc)
	.byte 0x0e, 8
	.balign 8, 0
.Lfde64_end:

.section .note.GNU-stack,"",@progbits
