# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Standalone RV64 Zicfiss shadow stack fixture (scenario zicfiss):
#   spin > riscv_zicfiss > _start
# _start enables the shadow stack with PR_SET_SHADOW_STACK_STATUS and exits
# with status 77 when the kernel refuses. riscv_zicfiss pushes ra with
# sspush and keeps no copy on the ordinary stack. Its CFI says that ra is
# saved at the address in ssp (CSR 0x011, DWARF 4096 + 0x011 = 4113),
# which perf neither samples nor dumps. The function reads ra back from
# the shadow stack before sspopchk checks it.

#ifdef ZICFISS_RAW
#define SSPUSH_RA	.insn 4, 0xce104073
#define SSPOPCHK_RA	.insn 4, 0xcdc0c073
#define SSRDP_T0	.insn 4, 0xcdc042f3
.equ riscv_zicfiss_untagged, 1
#else
#define SSPUSH_RA	sspush ra
#define SSPOPCHK_RA	sspopchk ra
#define SSRDP_T0	ssrdp t0
#endif

.text
.globl _start
.type _start, @function
_start:
.cfi_startproc
	.cfi_undefined ra
	li a0, 75			# PR_SET_SHADOW_STACK_STATUS
	li a1, 1			# PR_SHADOW_STACK_ENABLE
	li a2, 0
	li a3, 0
	li a4, 0
	li a7, 167			# prctl
	ecall
	bnez a0, 2f
	li s1, 40
1:	li a0, 20000000
	call riscv_zicfiss
	addi s1, s1, -1
	bnez s1, 1b
	li a0, 0
	li a7, 93			# exit
	ecall
2:	li a0, 77
	li a7, 93
	ecall
.cfi_endproc
.size _start, .-_start

.globl riscv_zicfiss
.type riscv_zicfiss, @function
riscv_zicfiss:
.cfi_startproc
	SSPUSH_RA
	# DW_CFA_expression ra: DW_OP_bregx 4113 (ssp) 0
	.cfi_escape 0x10, 0x01, 0x04, 0x92, 0x91, 0x20, 0x00
	addi sp, sp, -16
	.cfi_def_cfa_offset 16
	sd s0, 0(sp)
	.cfi_offset s0, -16
	li s0, 0
	call spin
	ld s0, 0(sp)
	.cfi_restore s0
	addi sp, sp, 16
	.cfi_def_cfa_offset 0
	SSRDP_T0
	ld ra, 0(t0)
	.cfi_restore ra
	SSPOPCHK_RA
	ret
.cfi_endproc
.size riscv_zicfiss, .-riscv_zicfiss

.globl spin
.type spin, @function
spin:
.cfi_startproc
	addi a0, a0, -1
	bnez a0, spin
	ret
.cfi_endproc
.size spin, .-spin

.section .note.GNU-stack,"",@progbits
