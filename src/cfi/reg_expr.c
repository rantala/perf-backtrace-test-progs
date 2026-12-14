// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Driver for register/value DWARF expression and multi-hop DW_CFA_register
 * edge cases (src/cfi/reg_expr.S):
 *   expr_rip:           DW_CFA_expression for %rip pointing to a relocated RA
 *                       slot at 0(%rsp) while CFA-8 is zeroed, using DW_OP_bregx
 *                       and signed arithmetic/comparison opcodes
 *   val_expr_rip:       DW_CFA_val_expression computing %rip directly from an
 *                       XOR-encoded slot while CFA-8 is zeroed
 *   val_expr_reg:       portable DW_CFA_val_expression using DW_OP_breg12(0) to
 *                       recover caller %rbp
 *   val_expr_reg_opreg: consumer-specific DW_CFA_val_expression using DW_OP_reg12
 *                       (register location op in a value expression)
 *   reg_chain:          3-frame multi-hop DW_CFA_register chain (rbp->r12->r13
 *                       and rip->r14 while caller r14 is saved at CFA-24)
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

extern unsigned long cfi_expr_rip(unsigned long n);
extern unsigned long cfi_val_expr_rip(unsigned long n);
extern unsigned long cfi_val_expr_reg_outer(unsigned long n);
extern unsigned long cfi_val_expr_reg_opreg_outer(unsigned long n);
extern unsigned long cfi_reg_chain_outer(unsigned long n);

int main(int argc, char **argv)
{
	static const struct {
		const char *name;
		unsigned long (*run)(unsigned long);
	} scenarios[] = {
		{ "expr_rip", cfi_expr_rip },
		{ "val_expr_rip", cfi_val_expr_rip },
		{ "val_expr_reg", cfi_val_expr_reg_outer },
		{ "val_expr_reg_opreg", cfi_val_expr_reg_opreg_outer },
		{ "reg_chain", cfi_reg_chain_outer },
	};
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	size_t first = 0, end = sizeof(scenarios) / sizeof(scenarios[0]);

	if (argc > 3) {
		fprintf(stderr,
			"Usage: %s [rounds [expr_rip|val_expr_rip|val_expr_reg|val_expr_reg_opreg|reg_chain]]\n",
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
