// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * AArch64 unwinding edge cases (paired with src/aarch64/edge.S):
 *   sve_vg:        main > scenario_sve_vg > aarch64_sve_vg > spin (requires SVE)
 *   frameless_lr:  main > scenario_frameless_lr > aarch64_frameless_lr (x29 = 0, live x30)
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/auxv.h>

#ifndef HWCAP_SVE
#define HWCAP_SVE (1UL << 22)
#endif

static volatile unsigned long sink;
static unsigned long iters = 2000000;

extern unsigned long aarch64_sve_vg(unsigned long n);
extern unsigned long aarch64_frameless_lr(unsigned long n);
extern void aarch64_sigreturn_tramp(void);

__attribute__((noinline)) unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

__attribute__((noinline)) unsigned long scenario_sve_vg(unsigned long n)
{
	if (!(getauxval(AT_HWCAP) & HWCAP_SVE)) {
		fprintf(stderr, "SVE not supported on this CPU; skipping sve_vg\n");
		return 0;
	}
	return aarch64_sve_vg(n);
}

__attribute__((noinline)) unsigned long scenario_frameless_lr(unsigned long n)
{
	unsigned long r = aarch64_frameless_lr(n);

	sink = r;
	return r;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	const char *scenario = argc > 2 ? argv[2] : NULL;

	if (scenario && strcmp(scenario, "frameless_lr") && strcmp(scenario, "sve_vg")) {
		fprintf(stderr, "Unknown scenario: %s\n", scenario);
		return 2;
	}
	/* Reference trampoline so it is retained in the linked binary. */
	sink = (unsigned long)(uintptr_t)aarch64_sigreturn_tramp;

	for (int r = 0; r < rounds; r++) {
		if (!scenario || !strcmp(scenario, "frameless_lr"))
			sink += scenario_frameless_lr(iters);
		if (!scenario || !strcmp(scenario, "sve_vg"))
			sink += scenario_sve_vg(iters);
	}
	return 0;
}
