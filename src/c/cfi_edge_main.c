// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Driver for hand-crafted x86-64 CFI edge cases in cfi_edge.s:
 *
 *   signal_entry: main > cfi_signal_caller > sig_target_entry (offset 0)
 *                 > cfi_signal_tramp (.cfi_signal_frame) > spin
 *   reg_ra:       main > cfi_reg_ra (DW_CFA_register %rip in %rbx) > spin
 *   remember:     main > cfi_remember_state (nested remember/restore) > spin
 *   val_expr:     main > cfi_val_expr (def_cfa_expression, expression, val_expression) > spin
 *   prologue:     main > cfi_prologue_loop > tiny_leaf (prologue/epilogue/ret transitions)
 *   val_offset:   main > cfi_val_offset_outer > cfi_val_offset_mid
 *                 > cfi_val_offset_inner (DW_CFA_val_offset{,_sf}) > spin
 *   def_cfa_after_expr: main > cfi_def_cfa_after_expr
 *                 (DW_CFA_def_cfa_register after an expression) > spin
 *   deep_state:   main > cfi_deep_state (8-deep remember/restore,
 *                 32 explicit register rules) > spin
 *   deref_size:   main > cfi_deref_size (DW_OP_deref_size 3 and 5) > spin
 *   fde_boundary: main > cfi_fde_boundary > fde_boundary_leaf (return PC is
 *                 the first byte of the next FDE)
 *   stack_dump:   main > cfi_stack_dump > stack_dump_leaf (return address at
 *                 bytes 4088..4095 of the stack dump)
 *   stack_dump_short: the stack_dump workload recorded with a 4088-byte dump,
 *                 so the chain stops at stack_dump_leaf
 *
 * deref_size, fde_boundary and stack_dump{,_short} run only when named.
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

extern unsigned long cfi_signal_caller(unsigned long n);
extern unsigned long cfi_reg_ra(unsigned long n);
extern unsigned long cfi_remember_state(unsigned long n);
extern unsigned long cfi_val_expr(unsigned long n);
extern unsigned long cfi_prologue_loop(unsigned long n);
extern void cfi_fde_boundary(unsigned long n);
extern unsigned long cfi_stack_dump(unsigned long n);
extern unsigned long cfi_val_offset_outer(unsigned long n);
extern unsigned long cfi_deref_size(unsigned long n);
extern unsigned long cfi_def_cfa_after_expr(unsigned long n);
extern unsigned long cfi_deep_state(unsigned long n);

__attribute__((noinline, noreturn)) void fde_boundary_leaf(unsigned long n)
{
	unsigned long sum = 0;

	for (unsigned long i = 0; i < n; i++)
		sum += i ^ (sum >> 3);
	sink = sum;
	exit(0);
}

int main(int argc, char **argv)
{
	static const struct {
		const char *name;
		unsigned long (*run)(unsigned long);
		unsigned int multiplier;
	} scenarios[] = {
		{ "signal_entry", cfi_signal_caller, 1 },
		{ "reg_ra", cfi_reg_ra, 1 },
		{ "remember", cfi_remember_state, 1 },
		{ "val_expr", cfi_val_expr, 1 },
		{ "prologue", cfi_prologue_loop, 4 },
		{ "val_offset", cfi_val_offset_outer, 1 },
		{ "def_cfa_after_expr", cfi_def_cfa_after_expr, 1 },
		{ "deep_state", cfi_deep_state, 1 },
	};
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	size_t first = 0, end = sizeof(scenarios) / sizeof(scenarios[0]);

	if (argc > 3) {
		fprintf(stderr, "Usage: %s [rounds [scenario]]\n", argv[0]);
		return 2;
	}
	if (argc == 3) {
		if (!strcmp(argv[2], "deref_size")) {
			for (int r = 0; r < rounds; r++)
				sink = cfi_deref_size(iters);
			return 0;
		}
		if (!strcmp(argv[2], "fde_boundary")) {
			if (rounds > 0)
				cfi_fde_boundary(iters * (unsigned long)rounds);
			return 0;
		}
		if (!strcmp(argv[2], "stack_dump") || !strcmp(argv[2], "stack_dump_short")) {
			for (int r = 0; r < rounds; r++)
				sink = cfi_stack_dump(iters * 4);
			return 0;
		}
		while (first < end && strcmp(argv[2], scenarios[first].name) != 0)
			first++;
		if (first == end) {
			fprintf(stderr, "Unknown CFI scenario: %s\n", argv[2]);
			return 2;
		}
		end = first + 1;
	}
	for (int r = 0; r < rounds; r++) {
		for (size_t i = first; i < end; i++)
			sink = scenarios[i].run(iters * scenarios[i].multiplier);
	}
	return 0;
}
