// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * i386 unwinding edge cases (paired with src/x86/edge.S):
 *   ebp_below_sp: main > scenario_ebp_below_sp > x86_ebp_below_sp (%ebp < %esp, no CFI)
 *   sa_restorer:  main > scenario_sa_restorer > x86_rt_sigreturn_tramp > x86_sig_handler > spin
 */
#define _GNU_SOURCE
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

#define NOINLINE __attribute__((noinline))
#define SA_RESTORER_FLAG 0x04000000UL

struct kernel_sigaction32 {
	void (*k_sa_handler)(int);
	unsigned long k_sa_flags;
	void (*k_sa_restorer)(void);
	uint64_t k_sa_mask;
};

static volatile unsigned long sink;
static unsigned long iters = 2000000;

extern unsigned long x86_ebp_below_sp(unsigned long n);
extern unsigned long x86_ebp_zero_caller(unsigned long n);
extern void x86_rt_sigreturn_tramp(void);
extern void x86_sigreturn_tramp(void);

NOINLINE unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

NOINLINE static void x86_rt_sig_handler(int sig, siginfo_t *info, void *uctx)
{
	(void)sig;
	(void)info;
	(void)uctx;
	sink = spin(iters);
}

NOINLINE static void x86_legacy_sig_handler(int sig)
{
	(void)sig;
	sink = spin(iters);
}

NOINLINE void scenario_ebp_below_sp(int rounds)
{
	for (int r = 0; r < rounds; r++)
		sink += x86_ebp_below_sp(iters);
}

NOINLINE void scenario_ebp_zero_outer(int rounds)
{
	for (int r = 0; r < rounds; r++)
		sink += x86_ebp_zero_caller(iters);
}

NOINLINE void scenario_sa_restorer(int rounds)
{
	struct kernel_sigaction32 sa = { 0 };
	struct kernel_sigaction32 old = { 0 };

	/* RT signal frame (SA_SIGINFO -> kernel invokes rt_sigreturn trampoline). */
	sa.k_sa_handler = (void (*)(int))x86_rt_sig_handler;
	sa.k_sa_flags = SA_RESTORER_FLAG | SA_SIGINFO;
	sa.k_sa_restorer = x86_rt_sigreturn_tramp;
	if (syscall(SYS_rt_sigaction, SIGUSR1, &sa, &old, sizeof(sa.k_sa_mask)) != 0) {
		perror("rt_sigaction (rt)");
		exit(1);
	}
	for (int r = 0; r < rounds; r++)
		raise(SIGUSR1);

	/* Legacy signal frame (no SA_SIGINFO -> kernel invokes sigreturn trampoline). */
	sa.k_sa_handler = x86_legacy_sig_handler;
	sa.k_sa_flags = SA_RESTORER_FLAG;
	sa.k_sa_restorer = x86_sigreturn_tramp;
	if (syscall(SYS_rt_sigaction, SIGUSR1, &sa, NULL, sizeof(sa.k_sa_mask)) != 0) {
		perror("rt_sigaction (legacy)");
		exit(1);
	}
	for (int r = 0; r < rounds; r++)
		raise(SIGUSR1);

	syscall(SYS_rt_sigaction, SIGUSR1, &old, NULL, sizeof(old.k_sa_mask));
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	const char *scenario = argc > 2 ? argv[2] : NULL;

	if (scenario && strcmp(scenario, "ebp_below_sp") &&
	    strcmp(scenario, "sa_restorer") && strcmp(scenario, "ebp_zero_outer")) {
		fprintf(stderr, "Unknown scenario: %s\n", scenario);
		return 2;
	}
	sink = (unsigned long)(uintptr_t)x86_sigreturn_tramp;

	if (!scenario || !strcmp(scenario, "ebp_below_sp"))
		scenario_ebp_below_sp(rounds);
	if (!scenario || !strcmp(scenario, "sa_restorer"))
		scenario_sa_restorer(rounds);
	if (!scenario || !strcmp(scenario, "ebp_zero_outer"))
		scenario_ebp_zero_outer(rounds);
	return 0;
}
