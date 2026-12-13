# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Hand-crafted x86-64 CFI-less fallback and trampoline routines.
# Intentionally assembled with NO .cfi_* directives so unwinders must rely on
# instruction / trampoline heuristics rather than DWARF CFI.

.text

# --- 1. CFI-less Linux x86-64 rt_sigreturn trampoline ---
# Exact Linux kernel / glibc instruction sequence: mov $15, %rax; syscall
# (48 c7 c0 0f 00 00 00 0f 05).
.p2align 4
.globl nocfi_rt_sigreturn
.type nocfi_rt_sigreturn, @function
nocfi_rt_sigreturn:
	.byte 0x48, 0xc7, 0xc0, 0x0f, 0x00, 0x00, 0x00
	.byte 0x0f, 0x05
.size nocfi_rt_sigreturn, .-nocfi_rt_sigreturn

# --- 2. CFI-less, FP-less function for prologue/epilogue instruction decoding ---
# Caller passes iteration count in %rdi. %rbp is zeroed inside so frame-pointer
# fallback cannot succeed; recovery at nocfi_pro_mid / nocfi_epi_add / nocfi_epi_pop
# depends on prologue/epilogue instruction decoding.
.p2align 4
.globl nocfi_proepi_frame
.type nocfi_proepi_frame, @function
nocfi_proepi_frame:
	endbr64
	pushq %rbx
	pushq %r12
.globl nocfi_pro_mid
nocfi_pro_mid:
	subq $40, %rsp
	movq %rbp, 32(%rsp)
	xorl %ebp, %ebp
	movq %rdi, %rax
	addq $1, %rax
	movq 32(%rsp), %rbp
.globl nocfi_epi_add
nocfi_epi_add:
	addq $40, %rsp
.globl nocfi_epi_pop
nocfi_epi_pop:
	popq %r12
	popq %rbx
	ret
.size nocfi_proepi_frame, .-nocfi_proepi_frame

# --- 3. CFI-less lazy-binding PLT-shaped stub ---
# Matches AMD64 psABI Figure 5.2 (ff 25 disp32; 68 id; e9 cd).
# %rbp is zeroed by the caller wrapper so only the lazy-PLT decoder recovers the caller.
.p2align 4
.globl nocfi_plt_target
.type nocfi_plt_target, @function
nocfi_plt_target:
	movq %rdi, %rax
	addq $1, %rax
	ret
.size nocfi_plt_target, .-nocfi_plt_target

.p2align 4
.globl nocfi_lazy_plt_stub
.type nocfi_lazy_plt_stub, @function
nocfi_lazy_plt_stub:
	jmp *nocfi_plt_slot(%rip)
	.byte 0x68, 0x00, 0x00, 0x00, 0x00
	.byte 0xe9
	.long nocfi_plt_target - (. + 4)
.size nocfi_lazy_plt_stub, .-nocfi_lazy_plt_stub

.globl call_with_zero_rbp
.type call_with_zero_rbp, @function
call_with_zero_rbp:
.cfi_startproc
	pushq %rbp
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbp, 0
	xorl %ebp, %ebp
	movq %rdi, %rax
	movq %rsi, %rdi
	call *%rax
	popq %rbp
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbp
	ret
.cfi_endproc
.size call_with_zero_rbp, .-call_with_zero_rbp

.globl call_vsyscall_zero_rbp
.type call_vsyscall_zero_rbp, @function
call_vsyscall_zero_rbp:
.cfi_startproc
	pushq %rbp
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbp, 0
	xorl %ebp, %ebp
	movabsq $0xffffffffff600000, %rax
	xorl %esi, %esi
	call *%rax
	popq %rbp
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbp
	ret
.cfi_endproc
.size call_vsyscall_zero_rbp, .-call_vsyscall_zero_rbp

.data
.p2align 3
.globl nocfi_plt_slot
nocfi_plt_slot:
	.quad nocfi_plt_target

.section .note.GNU-stack,"",@progbits
