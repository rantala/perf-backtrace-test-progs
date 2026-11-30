// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * spin < f1 or f2 < main. Identical code folding gives f1 and f2 the
 * same entry address, so either name can represent the folded frame.
 */
#include <stdlib.h>

static volatile unsigned long sink;

__attribute__((noinline)) unsigned long spin(unsigned long n)
{
	unsigned long acc = 0;

	for (unsigned long i = 0; i < n; ++i)
		acc += i ^ (acc >> 3);
	sink = acc;
	return acc;
}

__attribute__((noinline)) unsigned long f1(unsigned long n)
{
	return spin(n) + 1;
}

__attribute__((noinline)) unsigned long f2(unsigned long n)
{
	return spin(n) + 1;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 32;

	for (int r = 0; r < rounds; ++r) {
		sink = f1(2000000);
		sink = f2(2000000);
	}
	return 0;
}
