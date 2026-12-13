# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# i386 (32-bit x86) unwinding edge cases:
#   x86_ebp_below_sp:       CFI-less function setting %ebp < %esp
#   x86_rt_sigreturn_tramp: CFI-less rt_sigreturn (mov $173, %eax; int $0x80)
#   x86_sigreturn_tramp:    CFI-less legacy sigreturn (pop %eax; mov $119, %eax; int $0x80)

.text

# --- 1. CFI-less function whose %ebp lies below %esp ---
# Exercises x86-frame-pointer-below-sp: rust-unwind stops cleanly instead of
# dereferencing an %ebp below %esp.
.p2align 4
.globl x86_ebp_below_sp
.type x86_ebp_below_sp, @function
x86_ebp_below_sp:
	pushl %ebp
	movl 8(%esp), %eax
	testl %eax, %eax
	jz .Lx86_done
	leal -64(%esp), %ebp
.Lx86_loop:
	subl $1, %eax
	jnz .Lx86_loop
.Lx86_done:
	popl %ebp
	ret
.size x86_ebp_below_sp, .-x86_ebp_below_sp

# --- 2. CFI-less i386 rt_sigreturn trampoline ---
.p2align 4
.globl x86_rt_sigreturn_tramp
.type x86_rt_sigreturn_tramp, @function
x86_rt_sigreturn_tramp:
	movl $173, %eax
.globl x86_rt_sigreturn_int80
x86_rt_sigreturn_int80:
	int $0x80
.size x86_rt_sigreturn_tramp, .-x86_rt_sigreturn_tramp

# --- 3. CFI-less i386 legacy sigreturn trampoline ---
.p2align 4
.globl x86_sigreturn_tramp
.type x86_sigreturn_tramp, @function
x86_sigreturn_tramp:
	popl %eax
.globl x86_sigreturn_mov
x86_sigreturn_mov:
	movl $119, %eax
.globl x86_sigreturn_int80
x86_sigreturn_int80:
	int $0x80
.size x86_sigreturn_tramp, .-x86_sigreturn_tramp

# --- 4. CFI-less FP frame whose caller cleared %ebp = 0 ---
# Exercises elfutils backends/i386_unwind.c rejecting prev_fp == 0 even when
# *(fp + 4) is a valid return address into a CFI-covered caller.
.p2align 4
.globl x86_ebp_zero_caller
.type x86_ebp_zero_caller, @function
x86_ebp_zero_caller:
	.cfi_startproc
	pushl %ebp
	.cfi_def_cfa_offset 8
	.cfi_offset %ebp, -8
	movl 8(%esp), %eax
	xorl %ebp, %ebp
	subl $4, %esp
	.cfi_adjust_cfa_offset 4
	pushl %eax
	.cfi_adjust_cfa_offset 4
	call x86_ebp_zero_outer
	addl $8, %esp
	.cfi_adjust_cfa_offset -8
	popl %ebp
	.cfi_restore %ebp
	.cfi_def_cfa_offset 4
	ret
	.cfi_endproc
.size x86_ebp_zero_caller, .-x86_ebp_zero_caller

.p2align 4
.globl x86_ebp_zero_outer
.type x86_ebp_zero_outer, @function
x86_ebp_zero_outer:
	pushl %ebp
	movl %esp, %ebp
	subl $4, %esp
	pushl 8(%ebp)
	call spin
	addl $8, %esp
	popl %ebp
	ret
.size x86_ebp_zero_outer, .-x86_ebp_zero_outer

.section .note.GNU-stack,"",@progbits
