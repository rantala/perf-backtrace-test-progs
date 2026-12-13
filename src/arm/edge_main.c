// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Armv7 hard-float unwinding edge cases (paired with src/arm/edge.S):
 *   interwork_vfp: main > arm_outer (A32) > thumb_mid (T32) > arm_vfp_lr (s0) > spin
 *   cantunwind:    main > scenario_cantunwind > arm_cantunwind_leaf (.cantunwind)
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static volatile unsigned long sink;
static unsigned long iters = 2000000;

extern unsigned long arm_outer(unsigned long n);
extern unsigned long arm_cantunwind_leaf(unsigned long n);
extern void arm_sigreturn_eabi(void);

__attribute__((noinline)) unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

__attribute__((noinline)) unsigned long scenario_cantunwind(unsigned long n)
{
	unsigned long r = arm_cantunwind_leaf(n);

	sink = r;
	return r;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	const char *scenario = argc > 2 ? argv[2] : NULL;

	if (scenario && strcmp(scenario, "interwork_vfp") && strcmp(scenario, "cantunwind")) {
		fprintf(stderr, "Unknown scenario: %s\n", scenario);
		return 2;
	}
	sink = (unsigned long)(uintptr_t)arm_sigreturn_eabi;

	for (int r = 0; r < rounds; r++) {
		if (!scenario || !strcmp(scenario, "interwork_vfp"))
			sink += arm_outer(iters);
		if (!scenario || !strcmp(scenario, "cantunwind"))
			sink += scenario_cantunwind(iters);
	}
	return 0;
}
