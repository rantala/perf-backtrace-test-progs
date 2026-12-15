// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
//
// Shadow stack (CET SHSTK) cases, driven by src/x86/shstk_main.c.
//
//   shstk_control: spin > shstk_control > main
//   shstk_ra:      spin > shstk_ra > main
//                  The return address slot on the ordinary stack is cleared
//                  while spin runs, and no register holds it. The only
//                  other copy is on the shadow stack, which the psABI
//                  gives no DWARF register and perf does not dump. The
//                  slot is restored from the shadow stack (RDSSP) before
//                  `ret`, which the shadow stack checks.
#include <cet.h>

.text
.p2align 4
.globl shstk_control
.type shstk_control,@function
shstk_control:
	.cfi_startproc
	_CET_ENDBR
	subq $8, %rsp
	.cfi_adjust_cfa_offset 8
	call spin
	addq $8, %rsp
	.cfi_adjust_cfa_offset -8
	ret
	.cfi_endproc
.size shstk_control, .-shstk_control

.p2align 4
.globl shstk_ra
.type shstk_ra,@function
shstk_ra:
	.cfi_startproc
	_CET_ENDBR
	pushq %rbx
	.cfi_adjust_cfa_offset 8
	.cfi_offset %rbx, -16
	# Without a shadow stack (the "any" smoke run), RDSSP leaves %rbx at 0
	# and the return address is kept in shstk_ra_copy instead.
	xorl %ebx, %ebx
	rdsspq %rbx
	testq %rbx, %rbx
	jnz 1f
	movq 8(%rsp), %rbx
	movq %rbx, shstk_ra_copy(%rip)
1:	xorl %ebx, %ebx
	movq $0, 8(%rsp)
	call spin
	xorl %ebx, %ebx
	rdsspq %rbx
	testq %rbx, %rbx
	jz 2f
	movq (%rbx), %rbx		# the shadow stack entry of our caller
	jmp 3f
2:	movq shstk_ra_copy(%rip), %rbx
3:	movq %rbx, 8(%rsp)
	popq %rbx
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbx
	ret
	.cfi_endproc
.size shstk_ra, .-shstk_ra

.bss
.p2align 3
shstk_ra_copy:
	.zero 8
