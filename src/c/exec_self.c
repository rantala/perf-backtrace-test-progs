// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Deterministic low-mapped self-exec PIE fixture (x86-64).
 *
 * Expected chain: exec_leaf > exec_caller > main, with exact caller
 * addresses matching CALLER_IP (__builtin_return_address(0) - 1) printed
 * to stdout alongside PID and the exec_leaf [start, end) address range.
 *
 * Default mode maps /proc/self/exe at 0x10000000 before execl()'ing itself
 * with --worker, leaving a lower pre-exec mapping in perf's map list
 * regardless of ASLR ordering. --direct runs exec_caller() without the
 * pre-exec mapping as a positive control.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define NOINLINE __attribute__((noinline))
#define LOW_ADDR ((void *)0x10000000UL)
#define CALLER_IP ((uintptr_t)__builtin_extract_return_addr(__builtin_return_address(0)) - 1)

extern char __start_exec_hot[], __stop_exec_hot[];
static volatile unsigned long sink;
static unsigned long iters = 2000000UL;
static uintptr_t caller_ip;
static uintptr_t main_ip;

__attribute__((noinline, section("exec_hot"))) unsigned long exec_leaf(unsigned long n)
{
	unsigned long sum = 0;

	caller_ip = CALLER_IP;
	for (unsigned long i = 0; i < n; i++)
		sum += i ^ (sum >> 3);
	sink = sum;
	return sum;
}

NOINLINE unsigned long exec_caller(int rounds)
{
	unsigned long sum = 0;

	main_ip = CALLER_IP;
	for (int r = 0; r < rounds; r++)
		sum += exec_leaf(iters);
	return sum + 1;
}

static int parse_rounds(const char *s)
{
	char *end = NULL;
	long val = strtol(s, &end, 10);

	if (!*s || (end && *end) || val <= 0 || val > 1000000)
		return -1;
	return (int)val;
}

int main(int argc, char **argv)
{
	int worker = 0;
	int direct = 0;
	int argi = 1;
	const char *rounds_str = "40";

	if (argc > 1 && strcmp(argv[1], "--worker") == 0) {
		worker = 1;
		argi = 2;
	} else if (argc > 1 && strcmp(argv[1], "--direct") == 0) {
		direct = 1;
		argi = 2;
	}
	if (argc == argi + 1) {
		rounds_str = argv[argi];
	} else if (argc > argi + 1) {
		fprintf(stderr, "Usage: %s [--direct|--worker] [rounds]\n", argv[0]);
		return 2;
	}

	int rounds = parse_rounds(rounds_str);

	if (rounds < 0) {
		fprintf(stderr, "Invalid rounds: %s\n", rounds_str);
		return 2;
	}

	if (!worker && !direct) {
		int fd = open("/proc/self/exe", O_RDONLY);

		if (fd < 0) {
			perror("open(/proc/self/exe)");
			return 1;
		}
		void *mapped = mmap(LOW_ADDR, 4096, PROT_READ | PROT_EXEC,
				    MAP_PRIVATE | MAP_FIXED_NOREPLACE, fd, 0);
		if (mapped != LOW_ADDR) {
			perror("mmap(LOW_ADDR)");
			close(fd);
			return 1;
		}
		close(fd);
		execl("/proc/self/exe", argv[0], "--worker", rounds_str, (char *)NULL);
		perror("execl");
		return 1;
	}

	if (worker && (uintptr_t)exec_leaf <= (uintptr_t)LOW_ADDR) {
		fprintf(stderr, "exec_leaf (%p) is not above %p\n",
			(void *)exec_leaf, LOW_ADDR);
		return 1;
	}

	sink = exec_caller(rounds);
	if (!caller_ip || !main_ip) {
		fprintf(stderr, "failed to capture caller addresses\n");
		return 1;
	}
	printf("%ld %#" PRIxPTR " %#" PRIxPTR " %#" PRIxPTR " %#" PRIxPTR "\n",
	       (long)getpid(), (uintptr_t)__start_exec_hot,
	       (uintptr_t)__stop_exec_hot, caller_ip, main_ip);
	return 0;
}
