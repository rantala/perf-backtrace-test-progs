// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Compiler-emitted noreturn call at the very last byte of a function,
 * modeled on elfutils/tests/backtrace-child.c. Built with -falign-functions=1
 * -fno-reorder-functions -fno-optimize-sibling-calls so the saved return PC
 * in noreturn_caller lands on byte 0 of the adjacent dummy_after().
 */
#include <stdarg.h>
#include <stdlib.h>

static volatile unsigned long sink;

__attribute__((noinline, noclone)) void dummy_before(void)
{
	__asm__ volatile("");
}

__attribute__((noinline, noclone, noreturn)) void noreturn_spin(unsigned long n, ...)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	exit(0);
}

__attribute__((noinline, noclone)) void noreturn_caller(unsigned long n)
{
	noreturn_spin(n, 1);
}

__attribute__((noinline, noclone)) void dummy_after(void)
{
	__asm__ volatile("");
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	dummy_before();
	dummy_after();
	if (rounds > 0)
		noreturn_caller(2000000UL * (unsigned long)rounds);
	return 0;
}
