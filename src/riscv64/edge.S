# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# RISC-V 64-bit (RV64) unwinding edge cases:
#   riscv_nocfi_fp:       CFI-less function with standard frame pointer (s0)
#   riscv_vec_epilogue:   def_cfa_expression followed by remember_state + def_cfa_offset
#   riscv_sigreturn_ecall: CFI-less Linux rt_sigreturn trampoline (li a7, 139; ecall)
#   riscv_c_jalr:         CFI-less indirect call with a two-byte link offset
#   riscv_millicode:      CFI-less 112-byte frame, ra and s0-s11 saved around spin
#   riscv_vlenb:          CFA expression sp + vlenb + 64, then a bad def_cfa_offset

.text

# --- 1. CFI-less function with standard RV64 frame pointer (s0/fp) ---
.p2align 2
.globl riscv_nocfi_fp
.type riscv_nocfi_fp, @function
riscv_nocfi_fp:
	addi sp, sp, -16
	sd ra, 8(sp)
	sd s0, 0(sp)
	addi s0, sp, 16
	call spin
	ld ra, 8(sp)
	ld s0, 0(sp)
	addi sp, sp, 16
	ret
.size riscv_nocfi_fp, .-riscv_nocfi_fp

# --- 2. GCC 15 RISC-V vector epilogue pattern ---
# Sets CFA via DW_CFA_def_cfa_expression, then enters a remember_state +
# def_cfa_offset block, then restores state before calling spin.
.p2align 2
.globl riscv_vec_epilogue
.type riscv_vec_epilogue, @function
riscv_vec_epilogue:
.cfi_startproc
	addi sp, sp, -16
	.cfi_def_cfa_offset 16
	sd ra, 8(sp)
	sd s0, 0(sp)
	.cfi_offset 1, -8
	.cfi_offset 8, -16
	# DW_CFA_def_cfa_expression (0x0f), len=2: DW_OP_breg2 16 (sp + 16)
	.cfi_escape 0x0f, 0x02, 0x72, 0x10
	bnez a0, .Lrv_work
	.cfi_remember_state
	.cfi_def_cfa_offset 16
	ld ra, 8(sp)
	ld s0, 0(sp)
	addi sp, sp, 16
	.cfi_def_cfa sp, 0
	ret
	.cfi_restore_state
.Lrv_work:
	call spin
	ld ra, 8(sp)
	ld s0, 0(sp)
	addi sp, sp, 16
	.cfi_def_cfa sp, 0
	.cfi_restore 1
	.cfi_restore 8
	ret
.cfi_endproc
.size riscv_vec_epilogue, .-riscv_vec_epilogue

# --- 3. CFI-less Linux RISC-V rt_sigreturn trampoline ---
.p2align 2
.globl riscv_sigreturn_tramp
.type riscv_sigreturn_tramp, @function
riscv_sigreturn_tramp:
	li a7, 139
.globl riscv_sigreturn_ecall_insn
riscv_sigreturn_ecall_insn:
	ecall
.size riscv_sigreturn_tramp, .-riscv_sigreturn_tramp

# --- 4. A fixed ra-4 lookup would land on the save, not the call. ---
.p2align 2
.globl riscv_c_jalr
.type riscv_c_jalr, @function
riscv_c_jalr:
	lla t0, spin
	addi sp, sp, -16
	c.sdsp ra, 8(sp)
	c.jalr t0
	ld ra, 8(sp)
	addi sp, sp, 16
	ret
.size riscv_c_jalr, .-riscv_c_jalr

# --- 5. libgcc __riscv_save_12 frame, with spin before the restores. ---
# 13 registers x 8 bytes, the RV64 stack_adj_base of rlist 15. Uncompressed
# so each slot is a single sd/ld. s0 is cleared so a frame-pointer walk
# cannot skip the stack slots.
.p2align 2
.globl riscv_millicode
.type riscv_millicode, @function
riscv_millicode:
.option norvc
	addi sp, sp, -112
	sd ra, 104(sp)
	sd s0, 96(sp)
	sd s1, 88(sp)
	sd s2, 80(sp)
	sd s3, 72(sp)
	sd s4, 64(sp)
	sd s5, 56(sp)
	sd s6, 48(sp)
	sd s7, 40(sp)
	sd s8, 32(sp)
	sd s9, 24(sp)
	sd s10, 16(sp)
	sd s11, 8(sp)
	li s0, 0
	li s11, 0
	call spin
	ld ra, 104(sp)
	ld s0, 96(sp)
	ld s1, 88(sp)
	ld s2, 80(sp)
	ld s3, 72(sp)
	ld s4, 64(sp)
	ld s5, 56(sp)
	ld s6, 48(sp)
	ld s7, 40(sp)
	ld s8, 32(sp)
	ld s9, 24(sp)
	ld s10, 16(sp)
	ld s11, 8(sp)
	addi sp, sp, 112
	ret
.option rvc
.size riscv_millicode, .-riscv_millicode

# --- 6. GCC 15 vector CFA: breg2 0 + bregx vlenb,64. ---
# vlenb is CSR 0xC22. The psABI DWARF number is 4096 + 0xC22 = 7202.
# def_cfa_offset while that expression is current is the epilogue bug.
# The nop is the return address of the call, so samples in spin use it.
.p2align 2
.globl riscv_vlenb
.type riscv_vlenb, @function
riscv_vlenb:
.cfi_startproc
	addi sp, sp, -16
	.cfi_def_cfa_offset 16
	sd ra, 8(sp)
	sd s0, 0(sp)
	.cfi_offset 1, -8
	.cfi_offset 8, -16
	# DW_CFA_def_cfa_expression, len 7:
	# DW_OP_breg2 0, DW_OP_bregx 7202, 64, DW_OP_plus
	.cfi_escape 0x0f, 0x07, 0x72, 0x00, 0x92, 0xa2, 0x38, 0x40, 0x22
	.cfi_remember_state
	.cfi_def_cfa_offset 64
	call spin
	nop
	.cfi_restore_state
	ld ra, 8(sp)
	ld s0, 0(sp)
	addi sp, sp, 16
	.cfi_def_cfa sp, 0
	.cfi_restore 1
	.cfi_restore 8
	ret
.cfi_endproc
.size riscv_vlenb, .-riscv_vlenb

.section .note.GNU-stack,"",@progbits
