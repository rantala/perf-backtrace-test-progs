// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Deep multi-level C++ inline expansion workload, modeled on
 * elfutils/tests/run-stack-i-test.sh. Four always_inline frames sit inside
 * inline_outer() and call the non-inlined inline_leaf() hot loop, testing
 * caller (pc - 1) inline expansion across libunwind and libdw.
 */
#include <cstdlib>

static volatile unsigned long sink;

__attribute__((noinline)) unsigned long inline_leaf(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

inline __attribute__((always_inline)) unsigned long inline_lv4(unsigned long n)
{
	sink ^= n;
	return inline_leaf(n + 1) + 1;
}

inline __attribute__((always_inline)) unsigned long inline_lv3(unsigned long n)
{
	sink ^= n;
	return inline_lv4(n + 1) + 1;
}

inline __attribute__((always_inline)) unsigned long inline_lv2(unsigned long n)
{
	sink ^= n;
	return inline_lv3(n + 1) + 1;
}

inline __attribute__((always_inline)) unsigned long inline_lv1(unsigned long n)
{
	sink ^= n;
	return inline_lv2(n + 1) + 1;
}

__attribute__((noinline)) unsigned long inline_outer(unsigned long n)
{
	return inline_lv1(n) + 1;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? std::atoi(argv[1]) : 40;

	for (int r = 0; r < rounds; r++)
		sink = inline_outer(2000000UL);
	return 0;
}
