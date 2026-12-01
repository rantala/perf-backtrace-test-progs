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
 */
#include <stdlib.h>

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

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	for (int r = 0; r < rounds; r++) {
		sink = cfi_signal_caller(iters);
		sink = cfi_reg_ra(iters);
		sink = cfi_remember_state(iters);
		sink = cfi_val_expr(iters);
		sink = cfi_prologue_loop(iters * 4);
	}
	return 0;
}
