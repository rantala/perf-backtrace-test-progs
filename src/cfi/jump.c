// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Clang CFI turns the indirect call in go() into a type check followed by
 * a call through leaf()'s jump table entry. LLD has emitted nested FDEs for
 * this shape and then dropped the outer one from .eh_frame_hdr.
 *
 * cfi_jump: main -> go. go() spins before each checked call, so samples
 * land in go(). The function pointer is read from a volatile object, so
 * LTO cannot resolve the call or drop the loop.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static volatile unsigned long sink;
static volatile unsigned long leaf_calls;

__attribute__((noinline)) static void leaf(void)
{
	leaf_calls++;
}

__attribute__((noinline)) void go(void (*fp)(void))
{
	unsigned long sum = sink;

	for (unsigned long i = 0; i < 2000000UL; i++)
		sum += i ^ (sum >> 3);
	sink = sum;
	fp();
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 1;
	void (*volatile fp)(void) = leaf;

	if (argc > 2 && strcmp(argv[2], "cfi_jump") != 0) {
		fprintf(stderr, "Unknown scenario: %s\n", argv[2]);
		return 2;
	}
	for (int i = 0; i < rounds; i++)
		go(fp);
	if (leaf_calls != (unsigned long)(rounds > 0 ? rounds : 0)) {
		fprintf(stderr, "expected %d checked calls, got %lu\n", rounds, leaf_calls);
		return 1;
	}
	return 0;
}
