// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * i386 FDE pointer encodings (paired with src/x86/datarel.S):
 *   datarel: main > datarel_frame > spin (DW_EH_PE_datarel initial_location)
 *   pcrel:   main > pcrel_frame > spin   (DW_EH_PE_pcrel control)
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static volatile unsigned long sink;

__attribute__((noinline)) unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

extern unsigned long datarel_frame(unsigned long n);
extern unsigned long pcrel_frame(unsigned long n);

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	int datarel = 1, pcrel = 1;

	if (argc > 3) {
		fprintf(stderr, "Usage: %s [rounds [datarel|pcrel]]\n", argv[0]);
		return 2;
	}
	if (argc == 3) {
		datarel = strcmp(argv[2], "datarel") == 0;
		pcrel = strcmp(argv[2], "pcrel") == 0;
		if (!datarel && !pcrel) {
			fprintf(stderr, "Unknown scenario: %s\n", argv[2]);
			return 2;
		}
	}
	for (int r = 0; r < rounds; r++) {
		if (datarel)
			sink += datarel_frame(2000000);
		if (pcrel)
			sink += pcrel_frame(2000000);
	}
	return 0;
}
