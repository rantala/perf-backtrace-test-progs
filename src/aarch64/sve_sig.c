// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * AArch64 SVE + signal fixture:
 *   1. sve_sig_frame(): spills live SVE vectors (VG/r46 CFA expression) across
 *      a synthetic .cfi_signal_frame ("zRS" CIE) trampoline (sve_sig_tramp).
 *   2. sve_sig_real_frame(): spills live SVE vectors (VG/r46 CFA expression)
 *      and delivers a real Linux AArch64 SIGUSR1 via rt_sigaction(134) +
 *      tgkill(131) into sve_real_handler() -> sve_sig_leaf(), exercising the
 *      kernel-created SVE rt_sigframe and rt_sigreturn trampoline.
 */
#include <arm_sve.h>
#include <stdint.h>

extern void sve_sig_tramp(void);
static volatile int real_sig_seen;

struct k_sigaction {
	void (*handler)(int);
	unsigned long flags;
	void (*restorer)(void);
	uint64_t mask;
};

static inline long sc4(long nr, long a0, long a1, long a2, long a3)
{
	register long x8 __asm__("x8") = nr;
	register long x0 __asm__("x0") = a0;
	register long x1 __asm__("x1") = a1;
	register long x2 __asm__("x2") = a2;
	register long x3 __asm__("x3") = a3;

	__asm__ volatile("svc #0"
			 : "+r"(x0)
			 : "r"(x8), "r"(x1), "r"(x2), "r"(x3)
			 : "memory");
	return x0;
}

__attribute__((noinline)) void sve_sig_leaf(void)
{
	for (unsigned long i = 0; i < 20000000; i++)
		__asm__ volatile("");
}

__attribute__((noinline)) void sve_sig_handler(void)
{
	sve_sig_leaf();
}

__attribute__((noinline)) void sve_real_handler(int sig)
{
	(void)sig;
	real_sig_seen++;
	sve_sig_leaf();
}

__attribute__((noinline)) svint32_t sve_sig_frame(svint32_t a, svint32_t b)
{
	sve_sig_tramp();
	return svadd_s32_z(svptrue_b32(), a, b);
}

__attribute__((noinline)) static void sve_raise_usr1(void)
{
	/* Deliver real SIGUSR1 (10) via getpid(172)/gettid(178)/tgkill(131). */
	long pid = sc4(172, 0, 0, 0, 0);
	long tid = sc4(178, 0, 0, 0, 0);

	sc4(131, pid, tid, 10, 0);
}

__attribute__((noinline)) svint32_t sve_sig_real_frame(svint32_t a, svint32_t b)
{
	sve_raise_usr1();
	return svadd_s32_z(svptrue_b32(), a, b);
}

void _start(void)
{
	struct k_sigaction sa = {
		.handler = sve_real_handler,
		.flags = 0,
		.restorer = 0,
		.mask = 0,
	};
	/* SYS_rt_sigaction = 134, SIGUSR1 = 10, sigsetsize = 8. */
	long rc = sc4(134, 10, (long)&sa, 0, 8);

	svint32_t a = svdup_n_s32(1);
	svint32_t b = svdup_n_s32(2);
	svint32_t s1 = sve_sig_frame(a, b);
	svint32_t s2 = sve_sig_real_frame(a, b);
	int32_t lane = svlasta_s32(svptrue_b32(), s1) + svlasta_s32(svptrue_b32(), s2);

	long status = (rc == 0 && real_sig_seen == 1 && lane == 6) ? 0 : 1;
	sc4(93, status, 0, 0, 0);
	__builtin_unreachable();
}
