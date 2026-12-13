// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static pthread_barrier_t ready;
static int rounds = 1;

static void check(int error, const char *what)
{
	if (error) {
		fprintf(stderr, "%s: %s\n", what, strerror(error));
		exit(1);
	}
}

__attribute__((noinline)) static unsigned long spin(unsigned long seed)
{
	for (unsigned long i = 0; i < 3000000; i++)
		seed += i ^ (seed >> 3);
	return seed;
}

static void *worker(void *unused)
{
	volatile unsigned long sink = 0;

	(void)unused;
	/* All worker TIDs must coexist before any worker can finish. */
	pthread_barrier_wait(&ready);
	for (int r = 0; r < rounds; r++)
		sink = spin(sink);
	return NULL;
}

int main(int argc, char **argv)
{
	const char *count = getenv("SCALE_THREADS");
	pthread_t threads[1000];
	pthread_attr_t attr;
	char *end;
	long n = count ? strtol(count, &end, 10) : 1000;

	if (n < 1 || n > 1000 || (count && *end)) {
		fprintf(stderr, "SCALE_THREADS must be between 1 and 1000\n");
		return 2;
	}
	if (argc > 1)
		rounds = atoi(argv[1]);
	check(pthread_barrier_init(&ready, NULL, n), "pthread_barrier_init");
	check(pthread_attr_init(&attr), "pthread_attr_init");
	check(pthread_attr_setstacksize(&attr, 256 * 1024), "pthread_attr_setstacksize");
	for (int i = 0; i < n; i++)
		check(pthread_create(&threads[i], &attr, worker, NULL), "pthread_create");
	for (int i = 0; i < n; i++)
		check(pthread_join(threads[i], NULL), "pthread_join");
	pthread_attr_destroy(&attr);
	pthread_barrier_destroy(&ready);
	return 0;
}
