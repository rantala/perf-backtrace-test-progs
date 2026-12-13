# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# before_exidx has no .fnstart, so the .ARM.exidx index begins at
# with_exidx. glibc's armhf unwind table has the same hole at the
# start of .text.

.syntax unified
.arch armv7-a
.text
.globl _start
.type _start, %function
_start:
	mov r0, #0
	mov r7, #1
	svc #0
.size _start, .-_start

.globl before_exidx
.type before_exidx, %function
before_exidx:
	nop
	bx lr
.size before_exidx, .-before_exidx

.fnstart
.globl with_exidx
.type with_exidx, %function
with_exidx:
	nop
	bx lr
.fnend
.size with_exidx, .-with_exidx

.section .note.GNU-stack,"",%progbits
