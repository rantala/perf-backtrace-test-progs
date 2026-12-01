// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Spin in a signal handler for a fault at the first instruction of a
 * function (x86-64):
 *
 *   fault_ill:  main > fault_caller > fault_ill_target (ud2 at entry)
 *               > [SIGILL frame] > fault_handler > fault_spin
 *   fault_segv: main > fault_caller > fault_segv_target (load from 0 at entry)
 *               > [SIGSEGV frame] > fault_handler > fault_spin
 *   fault_trap: main > fault_caller > fault_trap_target (int3 at entry)
 *               > [SIGTRAP frame] > fault_handler > fault_spin
 *
 * The handler resumes the target after the faulting instruction.
 */
#define _GNU_SOURCE
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ucontext.h>

#define NOINLINE __attribute__((noinline))

typedef unsigned long (*target_fn)(unsigned long);

extern unsigned long fault_ill_target(unsigned long);
extern unsigned long fault_segv_target(unsigned long);
extern unsigned long fault_trap_target(unsigned long);
extern const char fault_ill_resume[], fault_segv_resume[];

static volatile unsigned long sink;

NOINLINE unsigned long fault_spin(unsigned long n)
{
	unsigned long sum = 0;

	for (unsigned long i = 0; i < n; i++)
		sum += i ^ (sum >> 3);
	return sum;
}

NOINLINE void fault_handler(int sig, siginfo_t *info, void *context)
{
	ucontext_t *uc = context;
	greg_t *rip = &uc->uc_mcontext.gregs[REG_RIP];

	(void)info;
	sink = fault_spin(2000000);
	if (sig == SIGILL)
		*rip = (greg_t)fault_ill_resume;
	else if (sig == SIGSEGV)
		*rip = (greg_t)fault_segv_resume;
}

NOINLINE void fault_caller(target_fn target)
{
	sink = target(sink) + 1;
}

int main(int argc, char **argv)
{
	static const struct {
		const char *name;
		target_fn target;
	} scenarios[] = {
		{ "fault_ill", fault_ill_target },
		{ "fault_segv", fault_segv_target },
		{ "fault_trap", fault_trap_target },
	};
	const size_t count = sizeof(scenarios) / sizeof(scenarios[0]);
	struct sigaction sa = { .sa_sigaction = fault_handler, .sa_flags = SA_SIGINFO };
	size_t first = 0, end = count;
	long rounds = 40;
	char *tail = NULL;

	if (argc > 1)
		rounds = strtol(argv[1], &tail, 10);
	if (argc > 3 || (tail && *tail) || rounds < 1) {
		fprintf(stderr, "Usage: %s [rounds [fault_ill|fault_segv|fault_trap]]\n", argv[0]);
		return 2;
	}
	if (argc == 3) {
		while (first < count && strcmp(argv[2], scenarios[first].name) != 0)
			first++;
		if (first == count) {
			fprintf(stderr, "Unknown fault scenario: %s\n", argv[2]);
			return 2;
		}
		end = first + 1;
	}

	sigemptyset(&sa.sa_mask);
	if (sigaction(SIGILL, &sa, NULL) || sigaction(SIGSEGV, &sa, NULL) ||
	    sigaction(SIGTRAP, &sa, NULL)) {
		perror("sigaction");
		return 1;
	}
	for (long r = 0; r < rounds; r++)
		for (size_t i = first; i < end; i++)
			fault_caller(scenarios[i].target);
	return 0;
}
