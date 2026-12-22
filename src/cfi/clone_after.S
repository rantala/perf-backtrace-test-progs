// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Post-clone parent and child unwinding at the same instruction (x86-64).
 *
 * Parent expected chain at cfi_clone_shared:
 *   cfi_clone_after -> clone_caller -> main
 * Child expected bounded stop at cfi_clone_shared:
 *   cfi_clone_after (1 frame only; return address is undefined when %rax == 0)
 *
 * Uses the DW_CFA_val_expression pattern from musl's x86_64 clone.s: when
 * %rax != 0 (parent), read the return address from (%rsp); when %rax == 0
 * (child), yield 0 (undefined). The child's stack top holds a distinctive
 * non-zero poison value (0x11223344) passed to child_fn so ignoring %rax
 * fabricates a bogus frame instead of stopping cleanly.
 */
.text
.globl cfi_clone_after
.type cfi_clone_after,@function
cfi_clone_after:
	.cfi_startproc
	movq %rdx, %r9
	andq $-16, %rsi
	subq $8, %rsi
	movq $0x11223344, (%rsi)
	movl $56, %eax			/* __NR_clone */
	xorl %edx, %edx
	xorl %r10d, %r10d
	xorl %r8d, %r8d
	syscall
	.cfi_remember_state
	/* DW_CFA_val_expression for %rip (r16): rax != 0 ? *rsp : 0. */
	.cfi_escape 0x16, 16, 12
	.cfi_escape 0x70, 0, 0x28, 4, 0	/* DW_OP_breg0 0; DW_OP_bra +4 */
	.cfi_escape 0x30, 0x2f, 3, 0	/* DW_OP_lit0; DW_OP_skip +3 */
	.cfi_escape 0x77, 0, 0x06	/* DW_OP_breg7 0; DW_OP_deref */
.globl cfi_clone_shared
cfi_clone_shared:
	testl %eax, %eax
	jnz .Lclone_parent
	.cfi_undefined %rip
	xorl %ebp, %ebp
	popq %rdi
	call *%r9
	movl %eax, %edi
	movl $60, %eax			/* __NR_exit */
	syscall
	hlt
.Lclone_parent:
	.cfi_restore_state
	ret
	.cfi_endproc
.size cfi_clone_after, .-cfi_clone_after

.section .note.GNU-stack,"",@progbits
