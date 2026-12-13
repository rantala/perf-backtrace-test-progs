// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Driver for DWARF expression and CFA opcode edge cases (src/cfi/expr_edge.S):
 *   expr_bra:   DW_CFA_def_cfa_expression with DW_OP_bra, DW_OP_skip, rot/swap/over/pick
 *   expr_addr:  DW_OP_addr + DW_OP_deref reading .rodata in a PIE .debug_frame
 *   cfa_exotic: DW_CFA_advance_loc2, DW_CFA_def_cfa_sf, DW_CFA_def_cfa_offset_sf,
 *               DW_CFA_GNU_args_size, DW_CFA_GNU_negative_offset_extended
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

extern unsigned long cfi_expr_bra(unsigned long n);
extern unsigned long cfi_expr_addr(unsigned long n);
extern unsigned long cfi_cfa_exotic_outer(unsigned long n);

int main(int argc, char **argv)
{
	static const struct {
		const char *name;
		unsigned long (*run)(unsigned long);
	} scenarios[] = {
		{ "expr_bra", cfi_expr_bra },
		{ "expr_addr", cfi_expr_addr },
		{ "cfa_exotic", cfi_cfa_exotic_outer },
	};
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	size_t first = 0, end = sizeof(scenarios) / sizeof(scenarios[0]);

	if (argc > 3) {
		fprintf(stderr, "Usage: %s [rounds [expr_bra|expr_addr|cfa_exotic]]\n", argv[0]);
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
	return 0;
}
