# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# rdi = struct rseq, rsi = struct rseq_cs, rdx = spin count.
# rseq_cs is at offset 8. The signature is the 4 bytes before rseq_abort,
# and rseq_abort is outside [start_ip, start_ip + post_commit_offset).

.text
.globl rseq_section
.type rseq_section, @function
rseq_section:
.cfi_startproc
	movq %rsi, 8(%rdi)
	jmp rseq_abort
.globl rseq_commit
rseq_commit:
	.int 0x53053053
.size rseq_section, rseq_commit-rseq_section
.globl rseq_abort
.type rseq_abort, @function
rseq_abort:
	movq $0, 8(%rdi)
	movq %rdx, %rdi
	call spin
	ret
.cfi_endproc
.size rseq_abort, .-rseq_abort

.globl rseq_enter
.type rseq_enter, @function
rseq_enter:
.cfi_startproc
	jmp rseq_section
.cfi_endproc
.size rseq_enter, .-rseq_enter

.section .note.GNU-stack,"",@progbits
