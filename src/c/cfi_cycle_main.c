// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Robustness / negative CFI cases (cfi_cycle.s):
 *   self_cycle:  CFI loop (CFA = rsp + 0, RA points back into the same frame)
 *   bad_ra:      unmapped return address (0xdeadbeef00000000)
 *   missing_cfa: FDE with no CFA rule defined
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

extern unsigned long cfi_self_cycle(unsigned long n);
extern unsigned long cfi_bad_ra(unsigned long n);
extern unsigned long cfi_missing_cfa(unsigned long n);

int main(int argc, char **argv)
{
	static const struct {
		const char *name;
		unsigned long (*run)(unsigned long);
	} scenarios[] = {
		{ "self_cycle", cfi_self_cycle },
		{ "bad_ra", cfi_bad_ra },
		{ "missing_cfa", cfi_missing_cfa },
	};
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	size_t first = 0, end = sizeof(scenarios) / sizeof(scenarios[0]);

	if (argc > 3) {
		fprintf(stderr, "Usage: %s [rounds [scenario]]\n", argv[0]);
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
