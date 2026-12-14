# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# AArch64 .cfi_signal_frame trampoline invoked from an active SVE frame.

.text
.balign 4
.globl sve_sig_tramp
.type sve_sig_tramp, @function
sve_sig_tramp:
	.cfi_startproc
	.cfi_signal_frame
	stp x29, x30, [sp, #-16]!
	.cfi_def_cfa_offset 16
	.cfi_offset x29, -16
	.cfi_offset x30, -8
	mov x29, sp
	bl sve_sig_handler
	ldp x29, x30, [sp], #16
	.cfi_def_cfa_offset 0
	.cfi_restore x30
	.cfi_restore x29
	ret
	.cfi_endproc
.size sve_sig_tramp, .-sve_sig_tramp

.section .note.GNU-stack,"",@progbits
