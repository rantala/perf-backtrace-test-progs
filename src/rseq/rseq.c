// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * rseq_abort: spin → rseq_abort → rseq_section → main
 * rseq_abort is the pc the kernel installs when it restarts the
 * section. The signature word is the instruction immediately before it.
 */
#define _GNU_SOURCE
#include <linux/rseq.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/syscall.h>

#ifndef __NR_rseq
#define __NR_rseq 334
#endif
#define RSEQ_SIG 0x53053053

static volatile unsigned long sink;
static unsigned long iters = 2000000;
static struct rseq area = {.cpu_id = (uint32_t)-1};
static struct rseq_cs cs;
extern __thread struct rseq __rseq_abi __attribute__((weak));
extern int __rseq_size __attribute__((weak));

__attribute__((noinline)) unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

extern char rseq_section[];
extern char rseq_commit[];
extern char rseq_abort[];
extern void rseq_enter(struct rseq *area, struct rseq_cs *cs, unsigned long n);

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	if (argc > 2 && strcmp(argv[2], "rseq_abort") != 0) {
		fprintf(stderr, "Unknown scenario: %s\n", argv[2]);
		return 2;
	}
	struct rseq *active = &area;
	if (&__rseq_size && __rseq_size >= 32) {
		active = &__rseq_abi;
	} else if (syscall(__NR_rseq, &area, 32, 0, RSEQ_SIG) != 0 &&
		   syscall(__NR_rseq, &area, sizeof area, 0, RSEQ_SIG) != 0) {
		perror("rseq");
		return 1;
	}
	cs.start_ip = (uint64_t)rseq_section;
	cs.post_commit_offset = (uint64_t)rseq_commit - (uint64_t)rseq_section;
	cs.abort_ip = (uint64_t)rseq_abort;
	for (int r = 0; r < rounds; r++)
		rseq_enter(active, &cs, iters);
	return 0;
}
