// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Driver for the shadow stack cases in src/x86/shstk.S, built with
 * -fcf-protection so that the executable is marked SHSTK-compatible.
 * glibc enables the shadow stack with GLIBC_TUNABLES=glibc.cpu.x86_shstk=on
 * on a CPU and kernel that support it (Linux 6.6 or newer).
 *
 *   shstk_control: spin > shstk_control > main
 *   shstk_ra:      spin > shstk_ra > main (stack return address cleared)
 *   shstk_signal:  spin > shstk_handler > [signal frame] > shstk_signal > main
 *                  The kernel pushes a restore token on the shadow stack
 *                  for the signal, and the ordinary signal frame is as usual.
 *
 * The program exits with status 77 when the shadow stack is not enabled,
 * unless the last argument is "any".
 */
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

#ifndef ARCH_SHSTK_STATUS
#define ARCH_SHSTK_STATUS 0x5005
#endif
#ifndef ARCH_SHSTK_SHSTK
#define ARCH_SHSTK_SHSTK (1ULL << 0)
#endif

static volatile unsigned long sink;

__attribute__((noinline)) void spin(void)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < 2000000; i++)
		s += i ^ (s >> 3);
	sink = s;
}

void shstk_control(void);
void shstk_ra(void);

static volatile sig_atomic_t handled;

__attribute__((noinline)) static void shstk_handler(int sig)
{
	(void)sig;
	spin();
	handled++;
}

__attribute__((noinline)) void shstk_signal(void)
{
	raise(SIGUSR1);
	__asm__ volatile("" ::: "memory");
}

static int shstk_enabled(void)
{
	unsigned long long features = 0;

	if (syscall(SYS_arch_prctl, ARCH_SHSTK_STATUS, &features) != 0)
		return 0;
	return !!(features & ARCH_SHSTK_SHSTK);
}

int main(int argc, char **argv)
{
	static const struct {
		const char *name;
		void (*run)(void);
	} scenarios[] = {
		{ "shstk_control", shstk_control },
		{ "shstk_ra", shstk_ra },
		{ "shstk_signal", shstk_signal },
	};
	size_t first = 0, end = sizeof(scenarios) / sizeof(scenarios[0]);
	int any = argc > 1 && !strcmp(argv[argc - 1], "any");
	int args = argc - any;
	int rounds = args > 1 ? atoi(argv[1]) : 40;
	struct sigaction sa = { .sa_handler = shstk_handler };

	if (args > 3) {
		fprintf(stderr, "Usage: %s [rounds [shstk_control|shstk_ra|shstk_signal]] [any]\n", argv[0]);
		return 2;
	}
	if (args == 3) {
		while (first < end && strcmp(argv[2], scenarios[first].name) != 0)
			first++;
		if (first == end) {
			fprintf(stderr, "Unknown scenario: %s\n", argv[2]);
			return 2;
		}
		end = first + 1;
	}
	if (!shstk_enabled() && !any) {
		fprintf(stderr, "the shadow stack is not enabled; run with GLIBC_TUNABLES=glibc.cpu.x86_shstk=on\n");
		return 77;
	}
	sigaction(SIGUSR1, &sa, NULL);
	for (int r = 0; r < rounds; r++) {
		for (size_t i = first; i < end; i++)
			scenarios[i].run();
	}
	return handled == (first <= 2 && end > 2 ? rounds : 0) ? 0 : 1;
}
