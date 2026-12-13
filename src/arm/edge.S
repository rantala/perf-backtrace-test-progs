# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Armv7 hard-float unwinding edge cases:
#   arm_outer (A32) > thumb_mid (T32) > arm_vfp_lr (LR in VFP s0) > spin
#   arm_cantunwind_leaf (.cantunwind in .ARM.exidx)
#   arm_sigreturn_eabi (mov r7, #173; svc #0)

.syntax unified
.fpu vfpv3-d16
.text

# --- 1. LR saved in VFP register s0 (DWARF column 64) ---
.arm
.p2align 2
.globl arm_vfp_lr
.type arm_vfp_lr, %function
arm_vfp_lr:
.cfi_startproc
.fnstart
	push {r4, lr}
	.save {r4, lr}
	.cfi_def_cfa_offset 8
	.cfi_offset 4, -8
	.cfi_offset 14, -4
	vmov s0, lr
	mov lr, #0
	# DW_CFA_register r14 (lr) -> r64 (s0)
	.cfi_register 14, 64
	bl spin
	vmov lr, s0
	.cfi_restore 14
	pop {r4, pc}
.fnend
.cfi_endproc
.size arm_vfp_lr, .-arm_vfp_lr

# --- 2. Thumb-2 intermediate frame ---
.thumb
.thumb_func
.p2align 2
.globl thumb_mid
.type thumb_mid, %function
thumb_mid:
.cfi_startproc
.fnstart
	push {r4, lr}
	.save {r4, lr}
	.cfi_def_cfa_offset 8
	.cfi_offset 4, -8
	.cfi_offset 14, -4
	blx arm_vfp_lr
	pop {r4, pc}
.fnend
.cfi_endproc
.size thumb_mid, .-thumb_mid

# --- 3. A32 caller entering Thumb ---
.arm
.p2align 2
.globl arm_outer
.type arm_outer, %function
arm_outer:
.cfi_startproc
.fnstart
	push {r4, lr}
	.save {r4, lr}
	.cfi_def_cfa_offset 8
	.cfi_offset 4, -8
	.cfi_offset 14, -4
	blx thumb_mid
	pop {r4, pc}
.fnend
.cfi_endproc
.size arm_outer, .-arm_outer

# --- 4. EXIDX CANTUNWIND leaf ---
.arm
.p2align 2
.globl arm_cantunwind_leaf
.type arm_cantunwind_leaf, %function
arm_cantunwind_leaf:
.fnstart
.cantunwind
	cmp r0, #0
	bxeq lr
.Larm_cu_loop:
	subs r0, r0, #1
	bne .Larm_cu_loop
	bx lr
.fnend
.size arm_cantunwind_leaf, .-arm_cantunwind_leaf

# --- 5. CFI-less Arm EABI rt_sigreturn trampoline ---
.arm
.p2align 2
.globl arm_sigreturn_eabi
.type arm_sigreturn_eabi, %function
arm_sigreturn_eabi:
	mov r7, #173
.globl arm_sigreturn_svc_insn
arm_sigreturn_svc_insn:
	svc #0
.size arm_sigreturn_eabi, .-arm_sigreturn_eabi

.section .note.GNU-stack,"",%progbits
