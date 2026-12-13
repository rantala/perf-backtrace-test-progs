// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Exercises CIE 'z' augmentation length handling:
 *   main > sized_aug_outer > sized_aug_inner > spin
 */
#include <stdlib.h>

static volatile unsigned long sink;
static unsigned long iters = 2000000;

extern unsigned long sized_aug_outer(unsigned long n);

__attribute__((noinline)) unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	for (int r = 0; r < rounds; r++)
		sink = sized_aug_outer(iters);
	return 0;
}
