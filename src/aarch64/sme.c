// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * AArch64 SME streaming mode fixture (scenario sme_vg):
 *   spin > sme_switch > sme_sve_frame > _start
 *
 * sme_sve_frame runs in streaming mode and keeps an SVE vector live across
 * its call, so its CFA is an expression on the vector granule register VG
 * (DWARF 46) with the streaming vector length. sme_switch calls the
 * non-streaming spin, so it saves VG before SMSTOP and describes the save
 * with DW_CFA_offset vg, as the AArch64 DWARF ABI requires of functions
 * that change VG. perf samples VG from the non-streaming vector length, so
 * an unwinder must take sme_sve_frame's VG from the saved slot.
 *
 * _start sets the non-streaming vector length to 16 bytes and the
 * streaming one to 64 or 32 bytes. It exits with status 77 when the two
 * cannot differ, since equal lengths would hide a missing VG restore.
 */
#include <arm_sve.h>

#define PR_SVE_SET_VL 50
#define PR_SME_SET_VL 63

static volatile unsigned long sink;

__attribute__((noinline)) void spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
}

__attribute__((noinline)) void sme_switch(unsigned long n) __arm_streaming
{
	spin(n);
}

__attribute__((noinline)) unsigned long sme_sve_frame(unsigned long n) __arm_streaming
{
	svuint64_t v = svdup_u64(n);

	sme_switch(n);
	return svaddv_u64(svptrue_b64(), v) / svcntd();
}

static long sys(long nr, long a0, long a1)
{
	register long x0 __asm__("x0") = a0;
	register long x1 __asm__("x1") = a1;
	register long x8 __asm__("x8") = nr;

	__asm__ volatile("svc #0" : "+r"(x0) : "r"(x1), "r"(x8) : "memory");
	return x0;
}

static __attribute__((noreturn)) void exit_with(long status)
{
	sys(93, status, 0);
	__builtin_unreachable();
}

void _start(void)
{
	unsigned long ok = 1, nvl, svl;

	sys(167, PR_SVE_SET_VL, 16);
	if (sys(167, PR_SME_SET_VL, 64) < 0)
		sys(167, PR_SME_SET_VL, 32);
	nvl = svcntb();
	__asm__ volatile("rdsvl %0, #1" : "=r"(svl));
	if (nvl == svl)
		exit_with(77);
	for (int r = 0; r < 40; r++)
		ok &= sme_sve_frame(20000000) == 20000000;
	exit_with(!ok);
}
