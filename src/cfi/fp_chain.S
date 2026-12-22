// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
// main -> outer -> bridge -> fp_first -> fp_second -> fp_third -> leaf.
// The three consecutive frame-pointer steps must leave the right %rsp
// for bridge's DWARF rule. The control adds CFI without changing the code.

.text
.globl bridge
.type bridge,@function
bridge:
	.cfi_startproc
	subq $24, %rsp
	.cfi_def_cfa_offset 32
	// fp_first's %rbp + 16 is this %rsp. Loading the word there
	// instead of using its address yields zero and loses outer.
	movq $0, (%rsp)
	call fp_first
	addq $24, %rsp
	.cfi_def_cfa_offset 8
	ret
	.cfi_endproc
.size bridge, .-bridge

.macro fp_frame name, callee
.type \name,@function
\name:
#ifdef WITH_CFI
	.cfi_startproc
#endif
	pushq %rbp
#ifdef WITH_CFI
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
#endif
	movq %rsp, %rbp
#ifdef WITH_CFI
	.cfi_def_cfa_register %rbp
#endif
	call \callee
	popq %rbp
#ifdef WITH_CFI
	.cfi_def_cfa %rsp, 8
	.cfi_restore %rbp
#endif
	ret
#ifdef WITH_CFI
	.cfi_endproc
#endif
.size \name, .-\name
.endm

fp_frame fp_first, fp_second
fp_frame fp_second, fp_third
fp_frame fp_third, leaf

.section .note.GNU-stack,"",@progbits
