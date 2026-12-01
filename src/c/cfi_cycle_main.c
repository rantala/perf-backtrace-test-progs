// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Robustness / negative CFI cases (cfi_cycle.s):
 *   self_cycle: CFI loop (CFA = rsp + 0, RA points back into the same frame)
 *   bad_ra:     unmapped return address (0xdeadbeef00000000)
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

extern unsigned long cfi_self_cycle(unsigned long n);
extern unsigned long cfi_bad_ra(unsigned long n);

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	for (int r = 0; r < rounds; r++) {
		sink = cfi_self_cycle(iters);
		sink = cfi_bad_ra(iters);
	}
	return 0;
}
