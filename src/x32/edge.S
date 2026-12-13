# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# ELFCLASS32 and EM_X86_64 together. perf must not select the i386
# unwinder for this file. qemu-i386 rejects the image for that reason.

.text
.globl _start
.type _start, @function
_start:
	call spin
	xor %edi, %edi
	mov $0x4000003c, %eax
	syscall
.size _start, .-_start

.globl spin
.type spin, @function
spin:
	ret
.size spin, .-spin

.section .note.GNU-stack,"",@progbits
