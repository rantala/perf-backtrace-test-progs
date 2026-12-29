# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Trailing .text FDE overwritten by patch_eh_hdr.py --mode tombstone so
# main, outer, and leaf remain in .eh_frame_hdr.

.text
.globl tombstone_pad
.type tombstone_pad,@function
tombstone_pad:
	.cfi_startproc
	ret
	.cfi_endproc
.size tombstone_pad, .-tombstone_pad

.section .note.GNU-stack,"",@progbits
