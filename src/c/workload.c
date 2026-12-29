// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * C workload. Every scenario ends in spin(), a hot loop, so nearly all
 * samples have a known, deep user space call chain:
 *
 *   recursion:  main > scenario_recursion > recurse x20 > spin
 *   qsort:      main > scenario_qsort > qsort (libc) > cmp_spin > spin
 *   shlib:      main > scenario_shlib > lib_outer > lib_inner (libwork.so) > shlib_cb > spin
 *   signal:     main > scenario_signal > raise (libc) > [signal frame] > sig_handler > spin
 *   alloca:     main > scenario_alloca > alloca_frame > spin
 *   thread:     start_thread (libc) > thread_fn > recurse x10 > spin
 *   pthreads:   4 concurrent workers running start_thread > thread_fn > recurse x10 > spin
 */
#define _POSIX_C_SOURCE 200112L
#include <alloca.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "work.h"

#define NOINLINE __attribute__((noinline))

static volatile unsigned long sink;
static unsigned long iters = 2000000;

#define STORE_SINK(v) __atomic_store_n(&sink, (v), __ATOMIC_RELAXED)
#define LOAD_SINK()   __atomic_load_n(&sink, __ATOMIC_RELAXED)

NOINLINE unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

#ifdef SPIN_FRAME_POINTER
	/* GCC can omit the frame pointer in a leaf with no stack slots. */
	__asm__ volatile("" : : "r" (__builtin_frame_address(0)));
#endif
	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	STORE_SINK(s);
	return s;
}

NOINLINE unsigned long recurse(int depth, unsigned long n)
{
	unsigned long result;

	if (depth == 0)
		return spin(n);

	/* Keep the compiler from turning recursion into an accumulation loop. */
	result = recurse(depth - 1, n);
	__asm__ volatile("" : "+r" (result));
	return result + (unsigned long)depth;
}

NOINLINE void scenario_recursion(void)
{
	STORE_SINK(recurse(20, iters));
}

static NOINLINE int cmp_spin(const void *a, const void *b)
{
	spin(iters / 64);
	return *(const int *)a - *(const int *)b;
}

NOINLINE void scenario_qsort(void)
{
	int v[16];

	for (int i = 0; i < 16; i++)
		v[i] = (i * 7919) % 16;
	qsort(v, 16, sizeof(v[0]), cmp_spin);
}

static NOINLINE unsigned long shlib_cb(unsigned long n)
{
	return spin(n) + 1;
}

NOINLINE void scenario_shlib(void)
{
	STORE_SINK(lib_outer(shlib_cb, iters));
}

static NOINLINE void sig_handler(int sig)
{
	STORE_SINK(spin(iters) + (unsigned long)sig);
}

NOINLINE void scenario_signal(void)
{
	raise(SIGUSR1);
	STORE_SINK(LOAD_SINK() + 1);
}

NOINLINE unsigned long alloca_frame(size_t sz, unsigned long n)
{
	char *buf = alloca(sz);		/* dynamic stack adjustment */

	memset(buf, 1, sz);
	return spin(n) + (unsigned long)buf[sz - 1];
}

NOINLINE void scenario_alloca(void)
{
	STORE_SINK(alloca_frame(512 + (LOAD_SINK() & 255), iters));
}

struct pthread_worker_arg {
	pthread_barrier_t *barrier;
	int rounds;
	unsigned long result;
};

static NOINLINE void *thread_fn(void *arg)
{
	struct pthread_worker_arg *wa = arg;
	int rounds = 1;
	unsigned long sum = 0;

	if (wa) {
		int rc = pthread_barrier_wait(wa->barrier);

		if (rc != 0 && rc != PTHREAD_BARRIER_SERIAL_THREAD) {
			fprintf(stderr, "pthread_barrier_wait: %s\n", strerror(rc));
			exit(1);
		}
		rounds = wa->rounds;
	}
	for (int r = 0; r < rounds; r++)
		sum += recurse(10, iters);
	if (wa)
		wa->result = sum;
	else
		STORE_SINK(sum);
	return NULL;
}

NOINLINE void scenario_thread(void)
{
	pthread_t t;
	int err = pthread_create(&t, NULL, thread_fn, NULL);

	if (err) {
		fprintf(stderr, "pthread_create: %s\n", strerror(err));
		exit(1);
	}
	pthread_join(t, NULL);
}

NOINLINE void scenario_pthreads(int rounds)
{
	enum { WORKERS = 4 };
	pthread_t threads[WORKERS];
	pthread_barrier_t barrier;
	struct pthread_worker_arg args[WORKERS];
	unsigned long total = 0;
	int err = pthread_barrier_init(&barrier, NULL, WORKERS);

	if (err) {
		fprintf(stderr, "pthread_barrier_init: %s\n", strerror(err));
		exit(1);
	}
	for (int i = 0; i < WORKERS; i++) {
		args[i].barrier = &barrier;
		args[i].rounds = rounds;
		args[i].result = 0;
		err = pthread_create(&threads[i], NULL, thread_fn, &args[i]);
		if (err) {
			fprintf(stderr, "pthread_create: %s\n", strerror(err));
			exit(1);
		}
	}
	for (int i = 0; i < WORKERS; i++) {
		pthread_join(threads[i], NULL);
		total += args[i].result;
	}
	STORE_SINK(total);
	pthread_barrier_destroy(&barrier);
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	struct sigaction sa = { .sa_handler = sig_handler };
	void (*scenario)(void) = NULL;
	int multi_thread = 0;

	if (argc == 3 && strcmp(argv[2], "c_signal") == 0)
		scenario = scenario_signal;
	else if (argc == 3 && strcmp(argv[2], "c_pthread") == 0)
		scenario = scenario_thread;
	else if (argc == 3 && strcmp(argv[2], "c_pthreads") == 0)
		multi_thread = 1;
	else if (argc == 3 && strcmp(argv[2], "c_shlib") == 0)
		scenario = scenario_shlib;
	else if (argc > 2) {
		fprintf(stderr, "Usage: %s [rounds [c_signal|c_pthread|c_pthreads|c_shlib]]\n", argv[0]);
		return 2;
	}

	if (sigaction(SIGUSR1, &sa, NULL) != 0) {
		perror("sigaction");
		return 1;
	}
	if (multi_thread) {
		scenario_pthreads(rounds);
		return 0;
	}
	for (int r = 0; r < rounds; r++) {
		if (scenario) {
			scenario();
			continue;
		}
		scenario_recursion();
		scenario_qsort();
		scenario_shlib();
		scenario_signal();
		scenario_alloca();
		scenario_thread();
	}
	return 0;
}
