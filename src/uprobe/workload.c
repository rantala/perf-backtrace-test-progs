// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Workload for uprobe recordings (tools/run-uprobe.sh). The runner attaches
 * the probes with `perf probe`, which needs root.
 *
 *   uretprobe:    spin > uprobe_mid > uprobe_outer > main
 *                 A uretprobe on uprobe_mid replaces its return address on
 *                 the stack with the [uprobes] trampoline while spin runs.
 *   uprobe_entry: uprobe_target > uprobe_loop > main
 *                 Samples of a uprobe on uprobe_target's first instruction, a
 *                 10-byte NOP that x86-64 kernels can optimize into a call to
 *                 the uprobe trampoline (src/uprobe/target.S).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NOINLINE __attribute__((noinline, noipa))

static volatile unsigned long sink;

NOINLINE unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

/* Calls spin(n) and returns 1. */
extern unsigned long uprobe_target(unsigned long n);

NOINLINE unsigned long uprobe_mid(unsigned long n)
{
	spin(n);
	return 1;
}

NOINLINE unsigned long uprobe_outer(unsigned long n)
{
	return uprobe_mid(n) + 1;
}

NOINLINE unsigned long uprobe_loop(unsigned long n)
{
	unsigned long s = 0;

	for (int i = 0; i < 20; i++)
		s += uprobe_target(n);
	return s + 1;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	const char *scenario = argc > 2 ? argv[2] : "uretprobe";
	int ret = !strcmp(scenario, "uretprobe");
	unsigned long got = 0;

	if (argc > 3 || (!ret && strcmp(scenario, "uprobe_entry"))) {
		fprintf(stderr, "Usage: %s [rounds [uretprobe|uprobe_entry]]\n", argv[0]);
		return 2;
	}
	for (int r = 0; r < rounds; r++)
		got += ret ? uprobe_outer(20000000) : uprobe_loop(1000000);
	if (got != (unsigned long)rounds * (ret ? 2 : 21)) {
		fprintf(stderr, "%s: unexpected result %lu\n", scenario, got);
		return 1;
	}
	return 0;
}
