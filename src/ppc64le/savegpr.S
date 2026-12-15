# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# ELFv2 out-of-line register save and restore routines, as GCC uses them at
# -Os. ppc_save_frame calls _savegpr0_29 before allocating its frame and
# tail-branches to _restgpr0_29 after freeing it. The routines are the ABI's
# sample implementation and have no CFI. Expected chains (scenario
# ppc_savegpr):
#   spin > ppc_save_frame > ppc_save_loop > _start
#   _savegpr0_29 > ppc_save_frame > ppc_save_loop > _start
#     The return address to ppc_save_frame is in LR, and ppc_save_frame's
#     own return address is in r0 (DW_CFA_register lr, r0).
#   _restgpr0_29 > ppc_save_loop > _start
#     ppc_save_frame has freed its frame and branched here, so the routine
#     returns to ppc_save_loop with the LR loaded from 16(r1). Until mtlr,
#     LR still holds the stale return address into ppc_save_frame.

.abiversion 2

.text
.globl _start
.type _start, @function
_start:
.cfi_startproc
	.cfi_undefined 65
	lis 3, 20000000@h
	ori 3, 3, 20000000@l
	bl ppc_save_loop
	li 0, 1
	li 3, 0
	sc
.cfi_endproc
.size _start, .-_start

# void ppc_save_loop(unsigned long n): n calls of ppc_save_frame.
.globl ppc_save_loop
.type ppc_save_loop, @function
ppc_save_loop:
.cfi_startproc
	mflr 0
	std 0, 16(1)
	.cfi_offset 65, 16
	stdu 1, -32(1)
	.cfi_def_cfa_offset 32
	mtctr 3
1:	bl ppc_save_frame
	bdnz 1b
	addi 1, 1, 32
	.cfi_def_cfa_offset 0
	ld 0, 16(1)
	mtlr 0
	.cfi_restore 65
	blr
.cfi_endproc
.size ppc_save_loop, .-ppc_save_loop

# The 64-byte frame holds the 32-byte ELFv2 header (back chain, CR, LR and
# TOC save slots) below the three saved registers. CTR stays live across
# spin, which only uses r3.
.globl ppc_save_frame
.type ppc_save_frame, @function
ppc_save_frame:
.cfi_startproc
	mflr 0
	.cfi_register 65, 0
	bl _savegpr0_29
	stdu 1, -64(1)
	.cfi_def_cfa_offset 64
	.cfi_offset 65, 16
	.cfi_offset 29, -24
	.cfi_offset 30, -16
	.cfi_offset 31, -8
	li 29, 0
	li 30, 0
	li 31, 0
	li 3, 40
	bl spin
	addi 1, 1, 64
	.cfi_def_cfa_offset 0
	b _restgpr0_29
.cfi_endproc
.size ppc_save_frame, .-ppc_save_frame

.globl spin
.type spin, @function
spin:
.cfi_startproc
	addi 3, 3, -1
	cmpdi 3, 0
	bne spin
	blr
.cfi_endproc
.size spin, .-spin

# The ELFv2 ABI's sample _savegpr0_N and _restgpr0_N, without CFI.
.globl _savegpr0_29
.type _savegpr0_29, @function
_savegpr0_29:
	std 29, -24(1)
	std 30, -16(1)
	std 31, -8(1)
	std 0, 16(1)
	blr
.size _savegpr0_29, .-_savegpr0_29

.globl _restgpr0_29
.type _restgpr0_29, @function
_restgpr0_29:
	ld 0, 16(1)
	ld 29, -24(1)
	mtlr 0
	ld 30, -16(1)
	ld 31, -8(1)
	blr
.size _restgpr0_29, .-_restgpr0_29

.section .note.GNU-stack,"",@progbits
