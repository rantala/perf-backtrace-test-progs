// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * RV64 unwinding edge cases (paired with src/riscv64/edge.S):
 *   nocfi_fp:     main > riscv_nocfi_fp (no CFI, s0 FP) > spin
 *   vec_epilogue: main > riscv_vec_epilogue (def_cfa_expression + remember_state) > spin
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static volatile unsigned long sink;
static unsigned long iters = 2000000;

extern unsigned long riscv_nocfi_fp(unsigned long n);
extern unsigned long riscv_vec_epilogue(unsigned long n);
extern void riscv_sigreturn_tramp(void);

__attribute__((noinline)) unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	const char *scenario = argc > 2 ? argv[2] : NULL;

	if (scenario && strcmp(scenario, "nocfi_fp") && strcmp(scenario, "vec_epilogue")) {
		fprintf(stderr, "Unknown scenario: %s\n", scenario);
		return 2;
	}
	sink = (unsigned long)(uintptr_t)riscv_sigreturn_tramp;

	for (int r = 0; r < rounds; r++) {
		if (!scenario || !strcmp(scenario, "nocfi_fp"))
			sink += riscv_nocfi_fp(iters);
		if (!scenario || !strcmp(scenario, "vec_epilogue"))
			sink += riscv_vec_epilogue(iters);
	}
	return 0;
}
