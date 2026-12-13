// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * tlsdesc: spin → tls_touch → main
 * Built with -mtls-dialect=gnu2. The TLS access is a call through a
 * TLSDESC stub in the loader, between tls_touch and its caller.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static volatile unsigned long sink;

extern unsigned int tls_bump(void);

__attribute__((noinline)) unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

__attribute__((noinline)) unsigned long tls_touch(unsigned long n)
{
	return spin(n) + tls_bump();
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	if (argc > 2 && strcmp(argv[2], "tlsdesc") != 0) {
		fprintf(stderr, "Unknown scenario: %s\n", argv[2]);
		return 2;
	}
	for (int r = 0; r < rounds; r++)
		sink += tls_touch(2000000);
	return 0;
}
