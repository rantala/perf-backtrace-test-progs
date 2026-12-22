// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * i386 unwinding edge cases (paired with src/x86/edge.S):
 *   ebp_below_sp: main > scenario_ebp_below_sp > x86_ebp_below_sp (%ebp < %esp, no CFI)
 *   sa_restorer / x86_sa_restorer:
 *                 main > scenario_sa_restorer > x86_rt_sigreturn_tramp > x86_rt_sig_handler > x86_rt_spin
 *                 main > scenario_sa_restorer > x86_sigreturn_tramp > x86_legacy_sig_handler > x86_legacy_spin
 *   x86_sa_restorer_adj:
 *                 same pair with legacy immediately before realtime (musl layout):
 *                 x86_adj_rt_spin / x86_adj_legacy_spin in scenario_sa_restorer_adj
 *   ebp_zero_outer: main > scenario_ebp_zero_outer > x86_ebp_zero_caller > x86_ebp_zero_outer > spin
 *   pc_thunk:     main > scenario_pc_thunk > x86_thunk_loop > __x86.get_pc_thunk.si
 *   pc_thunk_nocfi: main > scenario_pc_thunk_nocfi > x86_nocfi_thunk_loop > x86_nocfi_pc_thunk
 *   vdso_syscall: main > scenario_vdso_syscall > syscall > __kernel_vsyscall
 *                 glibc's syscall() enters the kernel through the vDSO's
 *                 __kernel_vsyscall, so user-mode samples there come from
 *                 the loop.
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
extern void x86_adj_sigreturn_tramp(void);
extern void x86_adj_rt_sigreturn_tramp(void);
extern unsigned long x86_thunk_loop(unsigned long n);
extern unsigned long x86_nocfi_thunk_loop(unsigned long n);

#define SPIN_LOOP(n, bias) do { \
	unsigned long _s = 0; \
	for (unsigned long _i = 0; _i < (n); _i++) \
		_s += _i ^ (_s >> 3); \
	sink = _s; \
	return _s + (bias); \
} while (0)

NOINLINE unsigned long spin(unsigned long n)
{
	SPIN_LOOP(n, 0);
}

NOINLINE static void unblock_sigusr1(void)
{
	sigset_t set;

	sigemptyset(&set);
	sigaddset(&set, SIGUSR1);
	if (sigprocmask(SIG_UNBLOCK, &set, NULL) != 0) {
		perror("sigprocmask");
		exit(1);
	}
}

NOINLINE unsigned long x86_rt_spin(unsigned long n)
{
	SPIN_LOOP(n, 1);
}

NOINLINE unsigned long x86_legacy_spin(unsigned long n)
{
	SPIN_LOOP(n, 2);
}

NOINLINE unsigned long x86_adj_rt_spin(unsigned long n)
{
	SPIN_LOOP(n, 3);
}

NOINLINE unsigned long x86_adj_legacy_spin(unsigned long n)
{
	SPIN_LOOP(n, 4);
}

NOINLINE static void x86_rt_sig_handler(int sig, siginfo_t *info, void *uctx)
{
	(void)sig;
	(void)info;
	(void)uctx;
	sink = x86_rt_spin(iters);
}

NOINLINE static void x86_legacy_sig_handler(int sig)
{
	(void)sig;
	sink = x86_legacy_spin(iters);
}

NOINLINE static void x86_adj_rt_sig_handler(int sig, siginfo_t *info, void *uctx)
{
	(void)sig;
	(void)info;
	(void)uctx;
	sink = x86_adj_rt_spin(iters);
}

NOINLINE static void x86_adj_legacy_sig_handler(int sig)
{
	(void)sig;
	sink = x86_adj_legacy_spin(iters);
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

	unblock_sigusr1();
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

NOINLINE void scenario_sa_restorer_adj(int rounds)
{
	struct kernel_sigaction32 sa = { 0 };
	struct kernel_sigaction32 old = { 0 };

	unblock_sigusr1();
	/*
	 * Adjacent musl layout: legacy landing PC equals RT restorer entry.
	 * Handler spin sampling tests RT pc-1 landing in the legacy restorer;
	 * sampling the legacy int $0x80 landing PC needs a syscall-entry event.
	 */
	sa.k_sa_handler = (void (*)(int))x86_adj_rt_sig_handler;
	sa.k_sa_flags = SA_RESTORER_FLAG | SA_SIGINFO;
	sa.k_sa_restorer = x86_adj_rt_sigreturn_tramp;
	if (syscall(SYS_rt_sigaction, SIGUSR1, &sa, &old, sizeof(sa.k_sa_mask)) != 0) {
		perror("rt_sigaction (adj rt)");
		exit(1);
	}
	for (int r = 0; r < rounds; r++)
		raise(SIGUSR1);

	sa.k_sa_handler = x86_adj_legacy_sig_handler;
	sa.k_sa_flags = SA_RESTORER_FLAG;
	sa.k_sa_restorer = x86_adj_sigreturn_tramp;
	if (syscall(SYS_rt_sigaction, SIGUSR1, &sa, NULL, sizeof(sa.k_sa_mask)) != 0) {
		perror("rt_sigaction (adj legacy)");
		exit(1);
	}
	for (int r = 0; r < rounds; r++)
		raise(SIGUSR1);

	syscall(SYS_rt_sigaction, SIGUSR1, &old, NULL, sizeof(old.k_sa_mask));
}

NOINLINE void scenario_pc_thunk(int rounds)
{
	for (int r = 0; r < rounds; r++)
		sink += x86_thunk_loop(5 * iters);
}

NOINLINE void scenario_pc_thunk_nocfi(int rounds)
{
	for (int r = 0; r < rounds; r++)
		sink += x86_nocfi_thunk_loop(5 * iters);
}

NOINLINE void scenario_vdso_syscall(int rounds)
{
	long pid = syscall(SYS_getpid);

	for (int r = 0; r < rounds; r++) {
		for (int i = 0; i < 200000; i++) {
			if (syscall(SYS_getpid) != pid) {
				fprintf(stderr, "getpid mismatch\n");
				exit(1);
			}
		}
	}
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	const char *scenario = argc > 2 ? argv[2] : NULL;

	if (scenario && strcmp(scenario, "ebp_below_sp") &&
	    strcmp(scenario, "sa_restorer") && strcmp(scenario, "x86_sa_restorer") &&
	    strcmp(scenario, "x86_sa_restorer_adj") && strcmp(scenario, "ebp_zero_outer") &&
	    strcmp(scenario, "pc_thunk") && strcmp(scenario, "pc_thunk_nocfi") &&
	    strcmp(scenario, "vdso_syscall")) {
		fprintf(stderr, "Unknown scenario: %s\n", scenario);
		return 2;
	}
	sink = (unsigned long)(uintptr_t)x86_sigreturn_tramp;

	if (!scenario || !strcmp(scenario, "ebp_below_sp"))
		scenario_ebp_below_sp(rounds);
	if (!scenario || !strcmp(scenario, "sa_restorer") || !strcmp(scenario, "x86_sa_restorer"))
		scenario_sa_restorer(rounds);
	if (!scenario || !strcmp(scenario, "x86_sa_restorer_adj"))
		scenario_sa_restorer_adj(rounds);
	if (!scenario || !strcmp(scenario, "ebp_zero_outer"))
		scenario_ebp_zero_outer(rounds);
	if (!scenario || !strcmp(scenario, "pc_thunk"))
		scenario_pc_thunk(rounds);
	if (!scenario || !strcmp(scenario, "pc_thunk_nocfi"))
		scenario_pc_thunk_nocfi(rounds);
	if (!scenario || !strcmp(scenario, "vdso_syscall"))
		scenario_vdso_syscall(rounds);
	return 0;
}
