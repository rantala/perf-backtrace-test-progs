// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * spin < descend x49 < main < libc startup < _start for the control.
 * With -fsplit-stack, __morestack frames connect the disjoint stack segments.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static volatile unsigned long sink;
static unsigned crossings;

__attribute__((noinline)) static unsigned long spin(void)
{
	unsigned long acc = 0;

	for (unsigned long i = 0; i < 1500000; ++i)
		acc += i ^ (acc >> 3);
	return acc;
}

__attribute__((noinline)) static unsigned long descend(unsigned n, uintptr_t parent)
{
	volatile unsigned char pad[1024];
	uintptr_t here = (uintptr_t)pad;
	unsigned long subtotal;

	pad[0] = (unsigned char)n;
	pad[sizeof(pad) - 1] = 37;
	if (parent && (here >= parent || parent - here > 4096))
		++crossings;
	subtotal = n ? descend(n - 1, here) : spin();
	return subtotal + pad[0] + pad[sizeof(pad) - 1];
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 20;

	for (int r = 0; r < rounds; ++r)
		sink = descend(48, 0);
	printf("Stack address discontinuities: %u\n", crossings);
	return 0;
}
