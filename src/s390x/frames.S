# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# s390x signal returns and a packed-stack frame, without a libc.
#
# s390_sigreturn: SIGUSR1 has SA_SIGINFO and returns through a CFI-less
#   rt_sigreturn trampoline (svc 173). SIGUSR2 has no SA_SIGINFO, so the
#   kernel builds the older non-RT frame, and the trampoline is svc 119
#   (__NR_sigreturn), which glibc also uses for such handlers.
#     spin_rt > s390x_rt_handler > s390x_rt_sigreturn_tramp > s390x_sig_loop > _start
#     spin_legacy > s390x_legacy_handler > s390x_sigreturn_tramp > s390x_sig_loop > _start
# s390_packed: a CFI-less frame with the -mpacked-stack -mbackchain layout.
#   The back chain is the topmost word of the 160-byte save area (152) and
#   the return address two words below it (136), instead of the standard
#   back chain at 0 and r14 at 112.
#     spin > s390x_packed > _start

SA_SIGINFO = 4
SA_RESTORER = 0x04000000
SIGUSR1 = 10
SIGUSR2 = 12

.data
.balign 8
rt_action:
	.quad s390x_rt_handler
	.quad SA_SIGINFO | SA_RESTORER
	.quad s390x_rt_sigreturn_tramp
	.quad 0
legacy_action:
	.quad s390x_legacy_handler
	.quad SA_RESTORER
	.quad s390x_sigreturn_tramp
	.quad 0

.text
.globl _start
.type _start, @function
_start:
.cfi_startproc
	.cfi_undefined %r14
	aghi %r15, -160
	.cfi_adjust_cfa_offset 160
	lghi %r0, 0
	stg %r0, 0(%r15)
	lghi %r2, SIGUSR1
	larl %r3, rt_action
	lghi %r4, 0
	lghi %r5, 8
	svc 174				# rt_sigaction
	ltgr %r2, %r2
	jnz .Lfail
	lghi %r2, SIGUSR2
	larl %r3, legacy_action
	lghi %r4, 0
	lghi %r5, 8
	svc 174
	ltgr %r2, %r2
	jnz .Lfail
	lghi %r2, 4000
	brasl %r14, s390x_sig_loop
	lgfi %r2, 2000000000
	brasl %r14, s390x_packed
	lghi %r2, 0
	svc 1
.Lfail:
	lghi %r2, 1
	svc 1
.cfi_endproc
.size _start, .-_start

# void s390x_sig_loop(long n): n rounds of kill(getpid(), SIGUSR1/SIGUSR2).
.globl s390x_sig_loop
.type s390x_sig_loop, @function
s390x_sig_loop:
.cfi_startproc
	stmg %r12, %r15, 96(%r15)
	.cfi_offset %r12, -64
	.cfi_offset %r13, -56
	.cfi_offset %r14, -48
	.cfi_offset %r15, -40
	aghi %r15, -160
	.cfi_adjust_cfa_offset 160
	lgr %r12, %r2
	svc 20				# getpid
	lgr %r13, %r2
0:	lgr %r2, %r13
	lghi %r3, SIGUSR1
	svc 37				# kill
	lgr %r2, %r13
	lghi %r3, SIGUSR2
	svc 37
	brctg %r12, 0b
	lmg %r12, %r15, 256(%r15)
	.cfi_restore %r12
	.cfi_restore %r13
	.cfi_restore %r14
	.cfi_restore %r15
	.cfi_def_cfa_offset 160
	br %r14
.cfi_endproc
.size s390x_sig_loop, .-s390x_sig_loop

.macro handler name, leaf
.globl \name
.type \name, @function
\name:
.cfi_startproc
	stmg %r14, %r15, 112(%r15)
	.cfi_offset %r14, -48
	.cfi_offset %r15, -40
	aghi %r15, -160
	.cfi_adjust_cfa_offset 160
	lgfi %r2, 1000000
	brasl %r14, \leaf
	lmg %r14, %r15, 272(%r15)
	.cfi_restore %r14
	.cfi_restore %r15
	.cfi_def_cfa_offset 160
	br %r14
.cfi_endproc
.size \name, .-\name
.endm

handler s390x_rt_handler, spin_rt
handler s390x_legacy_handler, spin_legacy

.globl s390x_rt_sigreturn_tramp
.type s390x_rt_sigreturn_tramp, @function
s390x_rt_sigreturn_tramp:
	svc 173				# __NR_rt_sigreturn
.size s390x_rt_sigreturn_tramp, .-s390x_rt_sigreturn_tramp

.globl s390x_sigreturn_tramp
.type s390x_sigreturn_tramp, @function
s390x_sigreturn_tramp:
	svc 119				# __NR_sigreturn
.size s390x_sigreturn_tramp, .-s390x_sigreturn_tramp

.globl s390x_packed
.type s390x_packed, @function
s390x_packed:
	stmg %r14, %r15, 136(%r15)	# r14 two words below the back chain
	lgr %r1, %r15
	aghi %r15, -160
	stg %r1, 152(%r15)		# back chain in the topmost save area word
	lghi %r11, 0			# not a live frame pointer
	brasl %r14, spin
	lg %r15, 152(%r15)
	lg %r14, 136(%r15)
	br %r14
.size s390x_packed, .-s390x_packed

.macro leaf name
.globl \name
.type \name, @function
\name:
.cfi_startproc
	brctg %r2, \name
	br %r14
.cfi_endproc
.size \name, .-\name
.endm

leaf spin
leaf spin_rt
leaf spin_legacy

.section .note.GNU-stack,"",@progbits
