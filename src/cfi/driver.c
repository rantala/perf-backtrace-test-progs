// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#include <stdlib.h>
#include <string.h>

extern unsigned long bridge(unsigned long n);
static volatile unsigned long sink;
int fde_tail_only;

__attribute__((noinline)) unsigned long outer(unsigned long n)
{
	return bridge(n) + 2;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	fde_tail_only = argc > 2 && strcmp(argv[2], "fde_nested_tail") == 0;
	if (rounds > 0)
		sink = outer(2000000UL * rounds);
	return 0;
}
