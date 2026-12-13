// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * x86-64 no-CFI fallback and trampoline cases (paired with fallback_asm.S):
 *
 *   sa_restorer: main > scenario_sa_restorer > nocfi_rt_sigreturn > sa_sig_handler > spin
 *   proepi:      main > scenario_proepi > call_with_zero_rbp > nocfi_proepi_frame
 *                (sampled at nocfi_pro_mid, nocfi_epi_add, nocfi_epi_pop)
 *   lazy_plt:    main > scenario_lazy_plt > call_with_zero_rbp > nocfi_lazy_plt_stub
 *   vsyscall:    main > scenario_vsyscall > [vsyscall] (when kernel maps vsyscall)
 */
#define _GNU_SOURCE
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <unistd.h>

#define NOINLINE __attribute__((noinline))
#define SA_RESTORER_FLAG 0x04000000UL

struct kernel_sigaction {
	void (*k_sa_handler)(int);
	unsigned long k_sa_flags;
	void (*k_sa_restorer)(void);
	uint64_t k_sa_mask;
};

static volatile unsigned long sink;
static unsigned long iters = 2000000;

extern void nocfi_rt_sigreturn(void);
extern unsigned long nocfi_proepi_frame(unsigned long x);
extern unsigned long nocfi_lazy_plt_stub(unsigned long x);
extern unsigned long call_with_zero_rbp(unsigned long (*fn)(unsigned long), unsigned long x);
extern int call_vsyscall_zero_rbp(struct timeval *tv);

NOINLINE unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

NOINLINE static void sa_sig_handler(int sig)
{
	(void)sig;
	sink = spin(iters);
}

NOINLINE void scenario_sa_restorer(int rounds)
{
	struct kernel_sigaction sa = { 0 };
	struct kernel_sigaction old = { 0 };

	sa.k_sa_handler = sa_sig_handler;
	sa.k_sa_flags = SA_RESTORER_FLAG;
	sa.k_sa_restorer = nocfi_rt_sigreturn;
	if (syscall(SYS_rt_sigaction, SIGUSR1, &sa, &old, sizeof(sa.k_sa_mask)) != 0) {
		perror("rt_sigaction");
		exit(1);
	}
	for (int r = 0; r < rounds; r++)
		raise(SIGUSR1);
	syscall(SYS_rt_sigaction, SIGUSR1, &old, NULL, sizeof(old.k_sa_mask));
}

NOINLINE unsigned long scenario_proepi(int rounds)
{
	unsigned long s = 0;

	for (int i = 0; i < rounds; i++)
		s += call_with_zero_rbp(nocfi_proepi_frame, (unsigned long)i);
	sink = s;
	return s;
}

NOINLINE unsigned long scenario_lazy_plt(int rounds)
{
	unsigned long s = 0;

	for (int i = 0; i < rounds; i++)
		s += call_with_zero_rbp(nocfi_lazy_plt_stub, (unsigned long)i);
	sink = s;
	return s;
}

static int has_vsyscall(void)
{
	FILE *fp = fopen("/proc/self/maps", "r");
	char line[256];
	int found = 0;

	if (!fp)
		return 0;
	while (fgets(line, sizeof(line), fp)) {
		if (strstr(line, "[vsyscall]")) {
			found = 1;
			break;
		}
	}
	fclose(fp);
	return found;
}

NOINLINE unsigned long scenario_vsyscall(int rounds)
{
	struct timeval tv;
	unsigned long s = 0;
	unsigned long n = (unsigned long)rounds * 50UL;

	if (!has_vsyscall()) {
		fprintf(stderr, "vsyscall page not mapped on this kernel; skipping\n");
		return 0;
	}
	for (unsigned long i = 0; i < n; i++) {
		call_vsyscall_zero_rbp(&tv);
		s += (unsigned long)tv.tv_usec;
	}
	sink = s;
	return s;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	const char *scenario = argc > 2 ? argv[2] : NULL;

	if (argc > 3) {
		fprintf(stderr, "Usage: %s [rounds [sa_restorer|proepi|lazy_plt|vsyscall]]\n", argv[0]);
		return 2;
	}
	if (rounds < 0)
		rounds = 0;
	if (scenario &&
	    strcmp(scenario, "sa_restorer") &&
	    strcmp(scenario, "proepi") &&
	    strcmp(scenario, "lazy_plt") &&
	    strcmp(scenario, "vsyscall")) {
		fprintf(stderr, "Unknown fallback scenario: %s\n", scenario);
		return 2;
	}
	if (!scenario || !strcmp(scenario, "sa_restorer"))
		scenario_sa_restorer(rounds);
	if (!scenario || !strcmp(scenario, "proepi"))
		scenario_proepi(rounds);
	if (!scenario || !strcmp(scenario, "lazy_plt"))
		scenario_lazy_plt(rounds);
	if (scenario && !strcmp(scenario, "vsyscall"))
		scenario_vsyscall(rounds);
	return 0;
}
