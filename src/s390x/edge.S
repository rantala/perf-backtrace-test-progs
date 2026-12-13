# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# s390x back chain. The ABI makes the word at 0(r15) optional; this frame
# stores it, and stores r14/r15 in the incoming save area. No CFI on the
# wrapper. Linked without .eh_frame_hdr so the FDE table is big-endian
# and unindexed.

.text
.globl _start
.type _start, @function
_start:
.cfi_startproc
	.cfi_undefined %r14
	aghi %r15, -160
	lghi %r0, 0
	stg %r0, 0(%r15)
	larl %r0, s390x_sigreturn_tramp
	lgfi %r2, 200000000
	brasl %r14, s390x_backchain
	svc 1
.cfi_endproc
.size _start, .-_start

.globl s390x_backchain
.type s390x_backchain, @function
s390x_backchain:
	stmg %r14, %r15, 112(%r15)
	lgr %r1, %r15
	aghi %r15, -160
	stg %r1, 0(%r15)		# back chain: previous frame
	lghi %r11, 0			# not a live frame pointer
	brasl %r14, spin
	lg %r14, 272(%r15)		# saved r14 in the caller's save area
	lg %r15, 0(%r15)
	br %r14
.size s390x_backchain, .-s390x_backchain

.globl s390x_sigreturn_tramp
.type s390x_sigreturn_tramp, @function
s390x_sigreturn_tramp:
	lghi %r1, 173			# __NR_rt_sigreturn
	svc 0
.size s390x_sigreturn_tramp, .-s390x_sigreturn_tramp

.globl spin
.type spin, @function
spin:
.cfi_startproc
	brctg %r2, spin
	br %r14
.cfi_endproc
.size spin, .-spin

.section .note.GNU-stack,"",@progbits
