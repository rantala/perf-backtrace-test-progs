// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/* Call a DSO symbol through a PLT entry from a known frame. */
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>

#define NOINLINE __attribute__((noinline))

extern unsigned long audit_target(unsigned long n);

static volatile unsigned long sink;

NOINLINE void audit_call(unsigned long n)
{
	sink = audit_target(n);
}

int main(int argc, char **argv)
{
	long rounds = 40;
	char *end = NULL;

	if (argc > 1)
		rounds = strtol(argv[1], &end, 10);
	if (argc > 2 || (end && *end) || rounds < 1 || rounds > INT_MAX) {
		fprintf(stderr, "usage: %s [rounds]\n", argv[0]);
		return 2;
	}

	for (long i = 0; i < rounds; i++)
		audit_call(2000000);
	return 0;
}
