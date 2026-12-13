// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Post-exec PIE unwinding fixture (indexed and --no-eh-frame-hdr variants).
 *
 * Built twice:
 *   -DEXEC_ROLE=0 (before): warms up briefly, then execv()s argv[2] (after)
 *                           on the leader thread (or a worker pthread with --worker).
 *   -DEXEC_ROLE=1 (after):  runs main > exec_outer > exec_mid > exec_leaf.
 */
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define NOINLINE __attribute__((noinline))

static volatile unsigned long sink;
static unsigned long iters = 2000000;

#if EXEC_ROLE == 0

struct worker_args {
	char *target;
	char *rounds;
};

NOINLINE static unsigned long pre_exec_spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

static void do_exec(char *target, char *rounds)
{
	char *argv[] = { target, rounds, NULL };

	execv(target, argv);
	perror("execv");
	_exit(127);
}

static void *worker_exec(void *arg)
{
	struct worker_args *wa = arg;

	pre_exec_spin(iters * 4);
	do_exec(wa->target, wa->rounds);
	return NULL;
}

int main(int argc, char **argv)
{
	if (argc < 3 || argc > 4) {
		fprintf(stderr, "Usage: %s <rounds> <after-exe> [--worker]\n", argv[0]);
		return 2;
	}
	int worker = (argc == 4 && strcmp(argv[3], "--worker") == 0);

	if (argc == 4 && !worker) {
		fprintf(stderr, "Unknown option: %s\n", argv[3]);
		return 2;
	}
	if (worker) {
		pthread_t th;
		struct worker_args wa = { argv[2], argv[1] };

		if (pthread_create(&th, NULL, worker_exec, &wa) != 0) {
			perror("pthread_create");
			return 1;
		}
		pthread_join(th, NULL);
		return 1;
	}
	pre_exec_spin(iters * 4);
	do_exec(argv[2], argv[1]);
	return 1;
}

#else

NOINLINE unsigned long exec_leaf(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

NOINLINE unsigned long exec_mid(unsigned long n)
{
	unsigned long r = exec_leaf(n);

	sink = r;
	return r;
}

NOINLINE unsigned long exec_outer(unsigned long n)
{
	unsigned long r = exec_mid(n);

	sink = r;
	return r;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	for (int r = 0; r < rounds; r++)
		sink = exec_outer(iters);
	return 0;
}

#endif
