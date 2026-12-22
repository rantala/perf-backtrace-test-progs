// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Driver for CIE encoding, ABI DW_CFA_restore, and DWARF expression bound
 * edge cases (src/cfi/encoding_edge.S):
 *   restore:    DW_CFA_restore %rbp back to CIE's unspecified/ABI same_value rule
 *   loop_ok:    40-iteration backward-branching DWARF expression ending at DW_OP_nop
 *   skip_end:   DW_OP_skip targeting one byte past the last expression opcode
 *   steps_over: 1200-iteration loop (~6000 steps, above libdw's 0x1000 cap)
 *   stack_mid:  70-deep push/pop stack (above libunwind's 64-slot cap, below libdw's 256)
 *   stack_over: 260-deep push/pop stack (above both caps; yields rsp+48 if unbounded)
 *   eh_aug:     legacy g++ v2 non-'z' "eh" CIE augmentation in .debug_frame
 *   zpr_uleb:   "zPR" CIE with DW_EH_PE_uleb128 personality in .debug_frame
 *   sdata2:     "zR" CIE with DW_EH_PE_sdata2 16-bit FDE pointers in .debug_frame
 *   aligned:    "zR" CIE with DW_EH_PE_aligned FDE pointers starting at 4 mod 8
 *   expr_mod:   CFA expression with DW_OP_mod on a negative (unsigned) operand
 *   div_zero:   invalid CFA expression dividing by zero (DW_OP_div)
 *   mod_zero:   invalid CFA expression dividing by zero (DW_OP_mod)
 *   code_align: .eh_frame CIE with code_alignment_factor 4
 *   ra_column:  .eh_frame CIE with return_address_register 11 (%r11)
 *   data_align: .eh_frame CIE with data_alignment_factor +8 and
 *               DW_CFA_offset_extended_sf / DW_CFA_def_cfa_offset_sf
 *   cie_v3:     .eh_frame CIE version 3 with a padded ULEB128 return column
 *   extended:   DW_CFA_offset_extended, DW_CFA_restore_extended and
 *               DW_CFA_advance_loc4 in an .eh_frame FDE
 *   unaligned_cfa: DW_CFA_expression reading %rip from 1(%rsp) (odd offset)
 *
 * Expected chains: spin > cfi_<case> > main, except
 *   restore:    spin > cfi_restore_inner > cfi_restore_outer > main
 *   data_align: spin > cfi_data_align_inner > cfi_data_align_outer > main
 *   extended:   spin > cfi_extended_inner > cfi_extended_outer > main
 *   div_zero, mod_zero, stack_over: stop after cfi_expr_<case>
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static volatile unsigned long sink;
static unsigned long iters = 2000000;

__attribute__((noinline)) unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

extern unsigned long cfi_restore_outer(unsigned long n);
extern unsigned long cfi_expr_loop_ok(unsigned long n);
extern unsigned long cfi_expr_skip_end(unsigned long n);
extern unsigned long cfi_expr_steps_over(unsigned long n);
extern unsigned long cfi_expr_stack_mid(unsigned long n);
extern unsigned long cfi_expr_stack_over(unsigned long n);
extern unsigned long cfi_eh_aug(unsigned long n);
extern unsigned long cfi_zpr_uleb(unsigned long n);
extern unsigned long cfi_sdata2(unsigned long n);
extern unsigned long cfi_aligned(unsigned long n);
extern unsigned long cfi_expr_mod(unsigned long n);
extern unsigned long cfi_expr_div_zero(unsigned long n);
extern unsigned long cfi_expr_mod_zero(unsigned long n);
extern unsigned long cfi_code_align(unsigned long n);
extern unsigned long cfi_ra_column(unsigned long n);
extern unsigned long cfi_data_align_outer(unsigned long n);
extern unsigned long cfi_cie_v3(unsigned long n);
extern unsigned long cfi_extended_outer(unsigned long n);
extern unsigned long cfi_unaligned_cfa(unsigned long n);

int main(int argc, char **argv)
{
	static const struct {
		const char *name;
		unsigned long (*run)(unsigned long);
	} scenarios[] = {
		{ "restore", cfi_restore_outer },
		{ "loop_ok", cfi_expr_loop_ok },
		{ "skip_end", cfi_expr_skip_end },
		{ "steps_over", cfi_expr_steps_over },
		{ "stack_mid", cfi_expr_stack_mid },
		{ "stack_over", cfi_expr_stack_over },
		{ "eh_aug", cfi_eh_aug },
		{ "zpr_uleb", cfi_zpr_uleb },
		{ "sdata2", cfi_sdata2 },
		{ "aligned", cfi_aligned },
		{ "expr_mod", cfi_expr_mod },
		{ "div_zero", cfi_expr_div_zero },
		{ "mod_zero", cfi_expr_mod_zero },
		{ "code_align", cfi_code_align },
		{ "ra_column", cfi_ra_column },
		{ "data_align", cfi_data_align_outer },
		{ "cie_v3", cfi_cie_v3 },
		{ "extended", cfi_extended_outer },
		{ "unaligned_cfa", cfi_unaligned_cfa },
	};
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	size_t first = 0, end = sizeof(scenarios) / sizeof(scenarios[0]);

	if (argc > 3) {
		fprintf(stderr,
			"Usage: %s [rounds [restore|loop_ok|skip_end|steps_over|stack_mid|stack_over|eh_aug|zpr_uleb|"
			"sdata2|aligned|expr_mod|div_zero|mod_zero|code_align|ra_column|data_align|cie_v3|extended|unaligned_cfa]]\n",
			argv[0]);
		return 2;
	}
	if (argc == 3) {
		while (first < end && strcmp(argv[2], scenarios[first].name) != 0)
			first++;
		if (first == end) {
			fprintf(stderr, "Unknown scenario: %s\n", argv[2]);
			return 2;
		}
		end = first + 1;
	}
	for (int r = 0; r < rounds; r++) {
		for (size_t i = first; i < end; i++)
			sink = scenarios[i].run(iters);
	}
	return (int)(sink & 0);
}
