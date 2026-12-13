// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * AArch64 SVE stack frame fixture. Calling sve_leaf() while holding live SVE
 * vector values forces Clang to spill SVE registers and emit a
 * DW_CFA_def_cfa_expression referencing the vector-length register (VG, r46).
 */
#include <arm_sve.h>

__attribute__((noinline)) void sve_leaf(void)
{
	for (unsigned long i = 0; i < 200000000; i++)
		__asm__ volatile("");
}

__attribute__((noinline)) svint32_t sve_frame(svint32_t a, svint32_t b)
{
	sve_leaf();
	return svadd_s32_z(svptrue_b32(), a, b);
}

void _start(void)
{
	svint32_t a = svdup_n_s32(1);
	svint32_t b = svdup_n_s32(2);
	svint32_t sum = sve_frame(a, b);
	int32_t lane = svlasta_s32(svptrue_b32(), sum);

	register long x0 __asm__("x0") = (lane == 3) ? 0 : 1;
	register long x8 __asm__("x8") = 93;
	__asm__ volatile("svc #0" :: "r"(x0), "r"(x8) : "memory");
	__builtin_unreachable();
}
