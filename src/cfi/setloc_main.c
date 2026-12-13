// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Exercises DW_CFA_set_loc relocation inside a shared library's .debug_frame:
 *   main > setloc_outer > setloc_bridge (libsetloc.so) > spin
 */
#include <stdlib.h>

static volatile unsigned long sink;
static unsigned long iters = 2000000;

extern unsigned long setloc_bridge(unsigned long (*cb)(unsigned long), unsigned long n);

__attribute__((noinline)) unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

__attribute__((noinline)) unsigned long setloc_outer(unsigned long n)
{
	unsigned long r = setloc_bridge(spin, n);

	sink = r;
	return r;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	for (int r = 0; r < rounds; r++)
		sink = setloc_outer(iters);
	return 0;
}
