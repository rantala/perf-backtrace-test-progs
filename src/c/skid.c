// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * main > skid_outer > skid_loop > skid_leaf
 *
 * skid_loop calls skid_leaf every few cycles. The leaf's 4 KiB frame moves
 * the stack pointer by more than 4 KiB at each call and return. A sample
 * whose IP and stack registers were captured at different times uses a
 * CFA rule with a stack pointer that is off by the frame size.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NOIPA __attribute__((noipa))

static volatile unsigned long sink;

NOIPA unsigned long skid_leaf(unsigned long x)
{
	volatile unsigned char frame[4096];

	frame[0] = (unsigned char)x;
	frame[sizeof(frame) - 1] = (unsigned char)(x >> 8);
	return frame[0] + frame[sizeof(frame) - 1];
}

NOIPA unsigned long skid_loop(unsigned long n)
{
	unsigned long sum = 0;

	for (unsigned long i = 0; i < n; i++)
		sum += skid_leaf(i ^ sum);
	return sum;
}

NOIPA void skid_outer(void)
{
	sink = skid_loop(1000000);
}

int main(int argc, char **argv)
{
	long rounds = 40;
	char *end = NULL;

	if (argc > 1)
		rounds = strtol(argv[1], &end, 10);
	if (argc > 3 || (end && *end) || rounds < 1 || (argc == 3 && strcmp(argv[2], "skid"))) {
		fprintf(stderr, "Usage: %s [rounds [skid]]\n", argv[0]);
		return 2;
	}
	for (long r = 0; r < rounds; r++)
		skid_outer();
	return 0;
}
