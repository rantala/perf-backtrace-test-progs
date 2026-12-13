# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# context_fn returns to start_context. %rip is undefined there, so a
# backtrace stops instead of walking into run_fiber. glibc and musl use
# the same marker at _start, clone, and __start_context.

.text
.globl start_context
.type start_context, @function
start_context:
.cfi_startproc
	.cfi_undefined %rip
	ret
.cfi_endproc
.size start_context, .-start_context

# rdi is a 16-byte-aligned stack top. Three pushes leave rsp 8 mod 16,
# which is what context_fn expects on entry.
.globl run_fiber
.type run_fiber, @function
run_fiber:
.cfi_startproc
	mov %rsp, %rax
	mov %rdi, %rsp
	push %rax
	lea .Lback(%rip), %rcx
	push %rcx
	lea start_context(%rip), %rcx
	push %rcx
	jmp context_fn
.Lback:
	pop %rsp
	ret
.cfi_endproc
.size run_fiber, .-run_fiber

.section .note.GNU-stack,"",@progbits
