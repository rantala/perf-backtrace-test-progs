// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * uprobe_target starts with the 10-byte NOP 66 2e 0f 1f 84 00 00 00 00 00
 * (cs nopw 0x0(%rax,%rax,1)). A uprobe on that instruction starts as an
 * int3. Kernels with optimized x86-64 uprobes then rewrite it into
 * `lea -0x80(%rsp), %rsp; call` to the [uprobes] trampoline.
 *
 * Defined as a naked C function (compiled with -fcf-protection=none) rather
 * than raw assembly so the compiler emits DW_AT_decl_file and DW_AT_decl_line
 * on its DWARF subprogram DIE, which `perf probe` requires when debuginfo is
 * present.
 */

extern unsigned long spin(unsigned long n);

__attribute__((naked, noinline))
unsigned long uprobe_target(unsigned long n)
{
	__asm__(
		".byte 0x66, 0x2e, 0x0f, 0x1f, 0x84, 0x00, 0x00, 0x00, 0x00, 0x00\n\t"
		"subq $8, %rsp\n\t"
		".cfi_def_cfa_offset 16\n\t"
		"call spin\n\t"
		"addq $8, %rsp\n\t"
		".cfi_def_cfa_offset 8\n\t"
		"movl $1, %eax\n\t"
		"ret"
	);
}
