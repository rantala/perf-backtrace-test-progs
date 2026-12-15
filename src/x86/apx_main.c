// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Driver for the APX CFI cases in src/x86/apx.S:
 *   apx_ra:  spin > apx_ra > main
 *   apx_cfa: spin > apx_cfa > main
 * The program exits with status 77 when the CPU or kernel does not enable
 * APX, so that offline checks can run it on any x86-64 host.
 */
#include <cpuid.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void apx_ra(void);
void apx_cfa(void);

static int apx_enabled(void)
{
	unsigned int a, b, c, d, lo, hi;

	/* CPUID.(7,1):EDX[21] is APX_F, CPUID.1:ECX[27] is OSXSAVE, XCR0[19] is APX state. */
	if (!__get_cpuid_count(7, 1, &a, &b, &c, &d) || !(d & (1u << 21)))
		return 0;
	if (!__get_cpuid(1, &a, &b, &c, &d) || !(c & (1u << 27)))
		return 0;
	__asm__ volatile("xgetbv" : "=a"(lo), "=d"(hi) : "c"(0));
	return (lo >> 19) & 1;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	const char *scenario = argc > 2 ? argv[2] : NULL;
	int ra = !scenario || !strcmp(scenario, "apx_ra");
	int cfa = !scenario || !strcmp(scenario, "apx_cfa");

	if (argc > 3 || (!ra && !cfa)) {
		fprintf(stderr, "Usage: %s [rounds [apx_ra|apx_cfa]]\n", argv[0]);
		return 2;
	}
	if (!apx_enabled()) {
		fprintf(stderr, "APX is not enabled on this CPU or kernel\n");
		return 77;
	}
	for (int r = 0; r < rounds; r++) {
		if (ra)
			apx_ra();
		if (cfa)
			apx_cfa();
	}
	return 0;
}
