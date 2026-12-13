# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Standalone AArch64 function emitting DW_CFA_AARCH64_negate_ra_state_with_pc
# (opcode 0x2c, FEAT_PAuth_LR), which elfutils libdw currently rejects with
# DWARF_E_INVALID_CFI.

.text
.globl pac_pc_fn
.type pac_pc_fn, @function
pac_pc_fn:
	.cfi_startproc
	stp x29, x30, [sp, #-16]!
	.cfi_def_cfa_offset 16
	.cfi_offset x29, -16
	.cfi_offset x30, -8
	.cfi_escape 0x2c
	bl pac_leaf
	.cfi_escape 0x2c
	ldp x29, x30, [sp], #16
	.cfi_def_cfa_offset 0
	.cfi_restore x29
	.cfi_restore x30
	ret
	.cfi_endproc
.size pac_pc_fn, .-pac_pc_fn

.section .note.GNU-stack,"",@progbits
