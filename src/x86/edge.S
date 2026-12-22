# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# i386 (32-bit x86) unwinding edge cases:
#   x86_ebp_below_sp:       CFI-less function setting %ebp < %esp
#   x86_rt_sigreturn_tramp: CFI-less rt_sigreturn (mov $173, %eax; int $0x80)
#   x86_sigreturn_tramp:    CFI-less legacy sigreturn (pop %eax; mov $119, %eax; int $0x80)
#   x86_adj_sigreturn_tramp, x86_adj_rt_sigreturn_tramp:
#                           same pair adjacent with no padding (musl layout)
#   __x86.get_pc_thunk.si:  PC thunk with CFI, as GCC emits it, called in a loop
#   x86_nocfi_pc_thunk:     the same thunk without CFI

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

# --- 3b. Adjacent i386 legacy + realtime restorers (musl layout) ---
# No alignment padding between them: x86_adj_rt_sigreturn_tramp starts at
# the legacy int $0x80 landing PC (x86_adj_sigreturn_tramp + 8). Sampling
# the handler spin leaves exercises the realtime restorer's pc-1 lookup
# landing in the legacy restorer; sampling the legacy landing PC itself
# requires a sigreturn syscall-entry sample.
.p2align 4
.globl x86_adj_sigreturn_tramp
.type x86_adj_sigreturn_tramp, @function
x86_adj_sigreturn_tramp:
	popl %eax
.globl x86_adj_sigreturn_mov
x86_adj_sigreturn_mov:
	movl $119, %eax
.globl x86_adj_sigreturn_int80
x86_adj_sigreturn_int80:
	int $0x80
.size x86_adj_sigreturn_tramp, .-x86_adj_sigreturn_tramp

.globl x86_adj_rt_sigreturn_tramp
.type x86_adj_rt_sigreturn_tramp, @function
x86_adj_rt_sigreturn_tramp:
	movl $173, %eax
.globl x86_adj_rt_sigreturn_int80
x86_adj_rt_sigreturn_int80:
	int $0x80
.size x86_adj_rt_sigreturn_tramp, .-x86_adj_rt_sigreturn_tramp
	.byte 0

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

# --- 5. PC thunks called in a loop ---
# i386 PIC code reads its own address with `call __x86.get_pc_thunk.<reg>`,
# which returns the return address in that register. A sample in the thunk
# sees the CFA at %esp+4 and the caller's return address at 0(%esp). The
# linker keeps one comdat copy of __x86.get_pc_thunk.si, which may be GCC's
# identical thunk from edge_main.c.
.section .text.__x86.get_pc_thunk.si,"axG",@progbits,__x86.get_pc_thunk.si,comdat
.globl __x86.get_pc_thunk.si
.hidden __x86.get_pc_thunk.si
.type __x86.get_pc_thunk.si, @function
__x86.get_pc_thunk.si:
	.cfi_startproc
	movl (%esp), %esi
	ret
	.cfi_endproc
.size __x86.get_pc_thunk.si, .-__x86.get_pc_thunk.si

.text
.p2align 4
.globl x86_nocfi_pc_thunk
.type x86_nocfi_pc_thunk, @function
x86_nocfi_pc_thunk:
	movl (%esp), %esi
	ret
.size x86_nocfi_pc_thunk, .-x86_nocfi_pc_thunk

# unsigned long x86_thunk_loop(unsigned long n): n calls of the CFI thunk.
# %ebp is cleared, so a frame-pointer walk cannot find the caller.
.p2align 4
.globl x86_thunk_loop
.type x86_thunk_loop, @function
x86_thunk_loop:
	.cfi_startproc
	pushl %ebp
	.cfi_adjust_cfa_offset 4
	.cfi_offset %ebp, -8
	pushl %esi
	.cfi_adjust_cfa_offset 4
	.cfi_offset %esi, -12
	movl 12(%esp), %ecx
	xorl %ebp, %ebp
.Lthunk_loop:
	call __x86.get_pc_thunk.si
	subl $1, %ecx
	jnz .Lthunk_loop
	movl %esi, %eax
	popl %esi
	.cfi_adjust_cfa_offset -4
	.cfi_restore %esi
	popl %ebp
	.cfi_adjust_cfa_offset -4
	.cfi_restore %ebp
	ret
	.cfi_endproc
.size x86_thunk_loop, .-x86_thunk_loop

# unsigned long x86_nocfi_thunk_loop(unsigned long n): n calls of the
# CFI-less thunk, from a frame with CFI.
.p2align 4
.globl x86_nocfi_thunk_loop
.type x86_nocfi_thunk_loop, @function
x86_nocfi_thunk_loop:
	.cfi_startproc
	pushl %ebp
	.cfi_adjust_cfa_offset 4
	.cfi_offset %ebp, -8
	pushl %esi
	.cfi_adjust_cfa_offset 4
	.cfi_offset %esi, -12
	movl 12(%esp), %ecx
	xorl %ebp, %ebp
.Lnocfi_thunk_loop:
	call x86_nocfi_pc_thunk
	subl $1, %ecx
	jnz .Lnocfi_thunk_loop
	movl %esi, %eax
	popl %esi
	.cfi_adjust_cfa_offset -4
	.cfi_restore %esi
	popl %ebp
	.cfi_adjust_cfa_offset -4
	.cfi_restore %ebp
	ret
	.cfi_endproc
.size x86_nocfi_thunk_loop, .-x86_nocfi_thunk_loop

.section .note.GNU-stack,"",@progbits
