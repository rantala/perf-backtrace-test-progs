// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Clang CFI turns the indirect call in go() into a checked jump.
 * LLD has emitted nested FDEs for this shape and then dropped the
 * outer one from .eh_frame_hdr.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void leaf(void) {}

__attribute__((noinline)) void go(void (*fp)(void))
{
	fp();
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 1;
	void (*fp)(void) = leaf;

	if (argc > 2 && strcmp(argv[2], "cfi_jump") != 0) {
		fprintf(stderr, "Unknown scenario: %s\n", argv[2]);
		return 2;
	}
	for (int i = 0; i < rounds; i++)
		go(fp);
	return 0;
}
