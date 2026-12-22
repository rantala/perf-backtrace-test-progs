// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Driver for post-clone parent/child unwinding at cfi_clone_shared.
 *
 * Expected parent chain: cfi_clone_after -> clone_caller -> main
 * Expected child stop:   cfi_clone_after (bounded stop, 1 frame)
 *
 * Prints:
 *   parent <pid>
 *   shared <hex addr of cfi_clone_shared>
 *   child <pid>   (one line per round)
 */
#define _GNU_SOURCE
#include <errno.h>
#include <inttypes.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>

extern long cfi_clone_after(unsigned long flags, void *stack_top, int (*fn)(unsigned long));
extern char cfi_clone_shared[];

static unsigned char child_stack[65536] __attribute__((aligned(16)));

static int child_fn(unsigned long arg)
{
	return arg == 0x11223344UL ? 0 : 1;
}

__attribute__((noinline)) static long clone_caller(void)
{
	long pid = cfi_clone_after(SIGCHLD, child_stack + sizeof(child_stack), child_fn);
	int status = 0;

	if (pid < 0) {
		errno = (int)-pid;
		perror("clone");
		exit(1);
	}
	if (waitpid((pid_t)pid, &status, 0) < 0 || !WIFEXITED(status) || WEXITSTATUS(status) != 0) {
		fprintf(stderr, "child %ld failed (status=%d)\n", pid, status);
		exit(1);
	}
	return pid;
}

static long parse_rounds(const char *s)
{
	char *end = NULL;
	long val = strtol(s, &end, 10);

	if (!s[0] || (end && *end) || val <= 0 || val > 1000)
		return -1;
	return val;
}

int main(int argc, char **argv)
{
	long rounds = 8;

	if (argc > 2) {
		fprintf(stderr, "Usage: %s [rounds]\n", argv[0]);
		return 2;
	}
	if (argc == 2) {
		rounds = parse_rounds(argv[1]);
		if (rounds < 0) {
			fprintf(stderr, "Invalid rounds: %s\n", argv[1]);
			return 2;
		}
	}

	printf("parent %ld\n", (long)getpid());
	printf("shared %#" PRIxPTR "\n", (uintptr_t)cfi_clone_shared);
	fflush(stdout);

	for (long i = 0; i < rounds; i++) {
		long child = clone_caller();

		printf("child %ld\n", child);
		fflush(stdout);
	}
	return 0;
}
