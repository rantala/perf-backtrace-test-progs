// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * outermost: spin → context_fn → start_context
 * The chain ends at start_context.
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

__attribute__((noinline)) void context_fn(void)
{
	spin(iters);
}

extern void run_fiber(void *stack_top);

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	unsigned char *stack;
	void *top;

	if (argc > 2 && strcmp(argv[2], "outermost") != 0) {
		fprintf(stderr, "Unknown scenario: %s\n", argv[2]);
		return 2;
	}
	stack = aligned_alloc(16, 1 << 16);
	if (!stack)
		return 1;
	top = stack + (1 << 16);
	for (int r = 0; r < rounds; r++)
		run_fiber(top);
	free(stack);
	return 0;
}
