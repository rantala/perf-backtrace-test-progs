/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com> */
/*
 * Both executables put SPIN in the same hot address range with distinct stack
 * frame sizes (PAD_WORDS), so reusing one process's unwind table for the other
 * fails to recover CALLER and main.
 */
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#ifndef PAD_WORDS
#define PAD_WORDS 2
#endif

extern char __start_hot[], __stop_hot[];
static volatile unsigned long sink;

__attribute__((noinline, section("hot"))) unsigned long SPIN(unsigned long n)
{
	volatile unsigned long pad[PAD_WORDS];
	unsigned long sum = 0;

	pad[0] = n;
	__asm__ volatile ("" : : "r" (pad) : "memory");
	for (unsigned long i = 0; i < n; i++)
		sum += i ^ (sum >> 3);
	return sum + pad[0];
}

__attribute__((noinline)) unsigned long CALLER(unsigned long n)
{
	return SPIN(n) + 1;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 100;

	printf("%ld %p %p\n", (long)getpid(), (void *)__start_hot, (void *)__stop_hot);
	for (int i = 0; i < rounds; i++)
		sink = CALLER(2000000UL + i);
	return 0;
}
