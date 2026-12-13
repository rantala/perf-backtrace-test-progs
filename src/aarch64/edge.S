# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# AArch64 unwinding edge cases:
#   aarch64_sve_vg:        CFA expression referencing UNW_AARCH64_VG (DWARF reg 46)
#   aarch64_frameless_lr:  CFI-less leaf with x29 = 0 and live x30 (LR)
#   aarch64_sigreturn_svc: CFI-less Linux rt_sigreturn trampoline (mov x8, #139; svc #0)

.text

# --- 1. SVE frame using UNW_AARCH64_VG (DWARF register 46) in CFA expression ---
.arch armv8-a+sve
.p2align 2
.globl aarch64_sve_vg
.type aarch64_sve_vg, @function
aarch64_sve_vg:
.cfi_startproc
	stp x29, x30, [sp, #-16]!
	.cfi_def_cfa_offset 16
	.cfi_offset 29, -16
	.cfi_offset 30, -8
	mov x29, sp
	rdvl x9, #1
	sub sp, sp, x9
	# CFA = sp + 16 + VG * 8 (VG is DWARF register 46 = 0x2e):
	# DW_CFA_def_cfa_expression (0x0f), len=8:
	#   DW_OP_breg31 16 [0x8f, 0x10]
	#   DW_OP_bregx 46, 0 [0x92, 0x2e, 0x00]
	#   DW_OP_lit8 [0x38], DW_OP_mul [0x1e], DW_OP_plus [0x22]
	.cfi_escape 0x0f, 0x08, 0x8f, 0x10, 0x92, 0x2e, 0x00, 0x38, 0x1e, 0x22
	bl spin
	rdvl x9, #1
	add sp, sp, x9
	.cfi_def_cfa sp, 16
	ldp x29, x30, [sp], #16
	.cfi_def_cfa_offset 0
	.cfi_restore 29
	.cfi_restore 30
	ret
.cfi_endproc
.size aarch64_sve_vg, .-aarch64_sve_vg

# --- 2. Frameless, CFI-less leaf with x29 = 0 and live x30 (LR) ---
.arch armv8-a
.p2align 2
.globl aarch64_frameless_lr
.type aarch64_frameless_lr, @function
aarch64_frameless_lr:
	cbz x0, .Laarch64_lr_done
	mov x9, x29
	mov x29, #0
.Laarch64_lr_loop:
	subs x0, x0, #1
	b.ne .Laarch64_lr_loop
	mov x29, x9
.Laarch64_lr_done:
	ret
.size aarch64_frameless_lr, .-aarch64_frameless_lr

# --- 3. CFI-less Linux AArch64 rt_sigreturn trampoline ---
.p2align 2
.globl aarch64_sigreturn_tramp
.type aarch64_sigreturn_tramp, @function
aarch64_sigreturn_tramp:
	mov x8, #139
.globl aarch64_sigreturn_svc_insn
aarch64_sigreturn_svc_insn:
	svc #0
.size aarch64_sigreturn_tramp, .-aarch64_sigreturn_tramp

.section .note.GNU-stack,"",@progbits
