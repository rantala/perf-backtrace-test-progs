// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
// main > outer > bridge > leaf. After unwinding leaf, the distance
// from its CFA (bridge's call-site rsp) to outer's rbp is STRIDE.
.text
.globl bridge
.type bridge,@function
bridge:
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
	// The call to bridge and push above already account for 16 bytes.
	subq $(STRIDE - 16), %rsp
	// Check the actual saved pointer in case the compiler changed outer.
	leaq STRIDE(%rsp), %rax
	cmpq %rax, (%rbp)
	je .Lvalid
	call abort@PLT
.Lvalid:
	// Fault in every intervening page so perf can copy the entire frame.
	movq %rdi, %rdx
	movq %rsp, %rdi
	movl $((STRIDE - 16) / 8), %ecx
	xorl %eax, %eax
	rep stosq
	movq %rdx, %rdi
	call leaf
	leave
#ifdef WITH_CFI
	.cfi_def_cfa %rsp, 8
	.cfi_restore %rbp
#endif
	ret
#ifdef WITH_CFI
	.cfi_endproc
#endif
.size bridge, .-bridge
.section .note.GNU-stack,"",@progbits
