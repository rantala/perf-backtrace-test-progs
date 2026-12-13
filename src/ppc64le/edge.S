# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# ELFv2 global entry sets up the TOC from r12. CFI starts at the local
# entry, so the two TOC instructions are outside every FDE.

.abiversion 2

.text
.globl _start
.type _start, @function
_start:
.cfi_startproc
	.cfi_undefined 65
	bcl 20, 31, 0f
0:	mflr 12
	addis 12, 12, ppc_entry-0b@ha
	addi 12, 12, ppc_entry-0b@l
	mtctr 12
	bctrl
	li 0, 1
	li 3, 0
	sc
.cfi_endproc
.size _start, .-_start

.globl ppc_entry
.type ppc_entry, @function
ppc_entry:
	addis 2, 12, .TOC.-ppc_entry@ha
	addi 2, 2, .TOC.-ppc_entry@l
.Lppc_local:
.cfi_startproc
	mflr 0
	std 0, 16(1)
	.cfi_offset 65, 16
	stdu 1, -32(1)
	.cfi_def_cfa_offset 32
	lis 3, 200000000@h
	ori 3, 3, 200000000@l
	bl ppc_backchain
	nop
	addi 1, 1, 32
	.cfi_def_cfa_offset 0
	ld 0, 16(1)
	mtlr 0
	.cfi_restore 65
	blr
.cfi_endproc
	.localentry ppc_entry, .Lppc_local-ppc_entry
.size ppc_entry, .-ppc_entry

# CFI-less ELFv2 backchain frame: *r1 holds caller SP, 16(caller SP) holds LR.
.globl ppc_backchain
.type ppc_backchain, @function
ppc_backchain:
	mflr 0
	std 0, 16(1)
	stdu 1, -32(1)
	bl spin
	nop
	addi 1, 1, 32
	ld 0, 16(1)
	mtlr 0
	blr
.size ppc_backchain, .-ppc_backchain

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

.section .note.GNU-stack,"",@progbits
