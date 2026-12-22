// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Negative PC-relative SLEB128 FDE initial_location in .eh_frame (x86-64).
 *
 * Expected chains:
 *   pcrel_sleb:   spin -> pcrel_sleb_frame -> main
 *   pcrel_sdata4: spin -> pcrel_sdata4_frame -> main
 *
 * Both frames execute identical code and reference earlier .text from their
 * .eh_frame FDEs. pcrel_sleb_frame is patched after linking from
 * DW_EH_PE_pcrel | DW_EH_PE_sdata4 (0x1b) to DW_EH_PE_pcrel | DW_EH_PE_sleb128
 * (0x19); pcrel_sdata4_frame keeps 0x1b as the control.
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

extern unsigned long pcrel_sleb_frame(unsigned long n);
extern unsigned long pcrel_sdata4_frame(unsigned long n);

static long parse_rounds(const char *s)
{
	char *end = NULL;
	long val = strtol(s, &end, 10);

	if (!s[0] || (end && *end) || val <= 0 || val > 1000000)
		return -1;
	return val;
}

int main(int argc, char **argv)
{
	long rounds = 40;
	const char *scenario = NULL;

	if (argc > 3) {
		fprintf(stderr, "Usage: %s [rounds [pcrel_sleb|pcrel_sdata4]]\n", argv[0]);
		return 2;
	}
	if (argc >= 2) {
		rounds = parse_rounds(argv[1]);
		if (rounds < 0) {
			fprintf(stderr, "Invalid rounds: %s\n", argv[1]);
			return 2;
		}
	}
	if (argc == 3) {
		scenario = argv[2];
		if (strcmp(scenario, "pcrel_sleb") && strcmp(scenario, "pcrel_sdata4")) {
			fprintf(stderr, "Unknown scenario: %s\n", scenario);
			return 2;
		}
	}
	for (long r = 0; r < rounds; r++) {
		if (!scenario || !strcmp(scenario, "pcrel_sleb"))
			sink = pcrel_sleb_frame(iters);
		if (!scenario || !strcmp(scenario, "pcrel_sdata4"))
			sink = pcrel_sdata4_frame(iters);
	}
	return 0;
}
