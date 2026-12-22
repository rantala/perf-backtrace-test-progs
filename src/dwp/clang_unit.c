// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Mixed GCC/Clang split-DWARF workload.
 *
 * Expected chain (dwp_mixed):
 *   dwp_leaf -> dwp_inline_inner -> dwp_inline_outer -> dwp_clang_caller -> main
 *
 * dwp_leaf is compiled with GCC (contributes .debug_line.dwo); this unit and
 * clang_inline.h are compiled with Clang (no .debug_line.dwo contribution).
 * dwp-mixed packages both .dwo files into dwp-mixed.dwp and removes the loose
 * .dwo files; dwp-mixed-loose keeps the loose .dwo files as the control.
 */
#include <stdio.h>
#include <stdlib.h>

#include "clang_inline.h"

static volatile unsigned long dwp_caller_sink;

__attribute__((noinline)) unsigned long dwp_clang_caller(unsigned long n)
{
	return dwp_inline_outer(n) + 1;
}

int main(int argc, char **argv)
{
	long rounds = 40;

	if (argc > 2) {
		fprintf(stderr, "Usage: %s [rounds]\n", argv[0]);
		return 2;
	}
	if (argc == 2) {
		char *end = NULL;

		rounds = strtol(argv[1], &end, 10);
		if (!argv[1][0] || (end && *end) || rounds <= 0 || rounds > 1000000) {
			fprintf(stderr, "Invalid rounds: %s\n", argv[1]);
			return 2;
		}
	}
	for (long r = 0; r < rounds; r++)
		dwp_caller_sink = dwp_clang_caller(2000000UL);
	return 0;
}
