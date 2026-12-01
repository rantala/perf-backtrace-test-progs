// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * main > pac_cross_dso > lib_outer > lib_inner > pac_spin > pac_leaf.
 * The short leaf runs often enough to sample its signing and return sequence.
 */
#include <asm/hwcap.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/auxv.h>
#include "../c/work.h"

#define NOINLINE __attribute__((noinline))

static volatile unsigned long sink;

static NOINLINE unsigned long pac_leaf(unsigned long value)
{
	return (value ^ (value >> 3)) + 1;
}

static NOINLINE unsigned long pac_spin(unsigned long count)
{
	unsigned long value = 0;

	for (unsigned long i = 0; i < count; i++)
		value = pac_leaf(value + i);
	return value;
}

static NOINLINE void pac_cross_dso(void)
{
	sink = lib_outer(pac_spin, 2000000);
}

int main(int argc, char **argv)
{
	long rounds = 40;
	char *end;

	if (argc == 2) {
		errno = 0;
		rounds = strtol(argv[1], &end, 10);
		if (errno || *end != '\0' || rounds < 1)
			rounds = 0;
	}
	if (argc > 2 || !rounds) {
		fprintf(stderr, "Usage: %s [rounds]\n", argv[0]);
		return 2;
	}
#ifdef PAC_REQUIRED
	if (!(getauxval(AT_HWCAP) & HWCAP_PACA)) {
		fprintf(stderr, "This variant requires AArch64 address authentication\n");
		return 1;
	}
#endif
	for (long r = 0; r < rounds; r++)
		pac_cross_dso();
	return 0;
}
