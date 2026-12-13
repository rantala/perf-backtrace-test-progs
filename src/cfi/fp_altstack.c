// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Non-monotonic stack switch inside a single captured stack dump
 * (paired with src/cfi/switch_call.S).
 *
 * mid_caller runs on mid_sp, switches rsp UP to high_sp for high_bridge,
 * which switches rsp DOWN to low_sp for alt_spin. perf's stack dump starts
 * at low_sp and contains all three frames, but unwinding from high_bridge
 * back to mid_caller encounters fp < sp — triggering libdw's x86_64_unwind
 * monotonicity check (sp >= fp) when built without CFI.
 */
#include <stdint.h>
#include <stdlib.h>

static volatile unsigned long sink;
static unsigned long iters = 2000000;
static void *g_low_sp;
static void *g_high_sp;

extern unsigned long switch_call(void *new_sp, unsigned long (*fn)(unsigned long),
				 unsigned long arg);

__attribute__((noinline)) unsigned long alt_spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

__attribute__((noinline)) unsigned long high_bridge(unsigned long n)
{
	return switch_call(g_low_sp, alt_spin, n) + 1;
}

__attribute__((noinline)) unsigned long mid_caller(unsigned long n)
{
	return switch_call(g_high_sp, high_bridge, n) + 1;
}

__attribute__((noinline)) unsigned long low_anchor(void *mid_sp, int rounds)
{
	volatile unsigned char low_buf[4096];

	low_buf[0] = 0;
	g_low_sp = (void *)(((uintptr_t)(low_buf + sizeof(low_buf)) - 16) & ~15ULL);
	for (int r = 0; r < rounds; r++)
		sink = switch_call(mid_sp, mid_caller, iters);
	return sink;
}

__attribute__((noinline)) unsigned long mid_anchor(int rounds)
{
	volatile unsigned char arena[16384];
	uintptr_t base;
	void *mid_sp;

	arena[0] = 0;
	base = ((uintptr_t)arena + 15) & ~15ULL;
	mid_sp = (void *)(base + 4096);
	g_high_sp = (void *)(base + 12288);
	return low_anchor(mid_sp, rounds) + 1;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 25;

	if (rounds > 0)
		sink = mid_anchor(rounds);
	return 0;
}
