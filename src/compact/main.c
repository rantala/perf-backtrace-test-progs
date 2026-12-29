// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Mixed DWARF 4 and DWARF 5 workload for mold's --compact-debug and
 * --separate-debug-file options:
 *
 *   compact_debug: main -> compact_main_outer (inlined) ->
 *                  compact_main_inner (inlined) -> compact_v4_caller ->
 *                  compact_v4_outer (inlined) -> compact_v4_inner (inlined) ->
 *                  compact_leaf
 *
 * Unreferenced functions in both units are garbage-collected by --gc-sections
 * so --compact-debug removes their DIEs, .debug_line sequences, and table
 * entries while preserving all inline callers and source locations.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "inline_chain.h"

static volatile unsigned long sink;

__attribute__((noinline, noipa)) unsigned long compact_leaf(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return 1;
}

static inline __attribute__((always_inline)) unsigned long compact_main_inner(unsigned long n)
{
	return compact_v4_caller(n) + 11;
}

static inline __attribute__((always_inline)) unsigned long compact_main_outer(unsigned long n)
{
	return compact_main_inner(n) + 13;
}

#define DEAD_V5(i)                                                              \
	__attribute__((noinline, noipa)) unsigned long compact_dead_v5_##i(     \
		unsigned long a, unsigned long b)                               \
	{                                                                       \
		unsigned long x = a + b * (i + 5UL);                            \
		return x ^ (x << ((i) + 1));                                    \
	}

DEAD_V5(0)
DEAD_V5(1)
DEAD_V5(2)
DEAD_V5(3)
DEAD_V5(4)
DEAD_V5(5)
DEAD_V5(6)
DEAD_V5(7)

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	unsigned long got = 0;

	if (argc > 3 || (argc == 3 && strcmp(argv[2], "compact_debug"))) {
		fprintf(stderr, "Usage: %s [rounds [compact_debug]]\n", argv[0]);
		return 2;
	}
	if (rounds < 0)
		rounds = 0;
	for (int r = 0; r < rounds; r++)
		got += compact_main_outer(2000000UL);
	if (got != (unsigned long)rounds * 40UL) {
		fprintf(stderr, "compact_debug: unexpected result %lu\n", got);
		return 1;
	}
	return 0;
}
