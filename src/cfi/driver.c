// SPDX-License-Identifier: MIT
#include <stdlib.h>

extern unsigned long bridge(unsigned long n);
static volatile unsigned long sink;

__attribute__((noinline)) unsigned long outer(unsigned long n)
{
	return bridge(n) + 2;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	if (rounds > 0)
		sink = outer(2000000UL * rounds);
	return 0;
}
