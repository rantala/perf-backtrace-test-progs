# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# RISC-V 64-bit (RV64) unwinding edge cases:
#   riscv_nocfi_fp:       CFI-less function with standard frame pointer (s0)
#   riscv_vec_epilogue:   def_cfa_expression followed by remember_state + def_cfa_offset
#   riscv_sigreturn_ecall: CFI-less Linux rt_sigreturn trampoline (li a7, 139; ecall)
#   riscv_c_jalr:         CFI-less indirect call with a two-byte link offset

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

.section .note.GNU-stack,"",@progbits
