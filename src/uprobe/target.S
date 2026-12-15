// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
//
// uprobe_target starts with the 10-byte NOP 66 2e 0f 1f 84 00 00 00 00 00
// (cs nopw 0x0(%rax,%rax,1)). A uprobe on that instruction starts as an
// int3. Kernels with optimized x86-64 uprobes then rewrite it into
// `lea -0x80(%rsp), %rsp; call` to the [uprobes] trampoline.

.text
.p2align 4
.globl uprobe_target
.type uprobe_target,@function
uprobe_target:
	.cfi_startproc
	.byte 0x66, 0x2e, 0x0f, 0x1f, 0x84, 0x00, 0x00, 0x00, 0x00, 0x00
	subq $8, %rsp
	.cfi_def_cfa_offset 16
	call spin
	addq $8, %rsp
	.cfi_def_cfa_offset 8
	movl $1, %eax
	ret
	.cfi_endproc
.size uprobe_target, .-uprobe_target

.section .note.GNU-stack,"",@progbits
