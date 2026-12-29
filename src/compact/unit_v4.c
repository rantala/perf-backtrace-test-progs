// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * DWARF 4 translation unit for the mold --compact-debug fixture.
 * Exposes compact_v4_caller with two nested inline frames (inline_chain.h and
 * this file) plus unreferenced functions for --gc-sections to discard.
 */
#include "inline_chain.h"

static inline __attribute__((always_inline)) unsigned long compact_v4_outer(unsigned long n)
{
	return compact_v4_inner(n) + 5;
}

__attribute__((noinline, noipa)) unsigned long compact_v4_caller(unsigned long n)
{
	return compact_v4_outer(n) + 7;
}

#define DEAD_V4(i)                                                              \
	__attribute__((noinline, noipa)) unsigned long compact_dead_v4_##i(     \
		unsigned long a, unsigned long b)                               \
	{                                                                       \
		unsigned long x = a * (i + 3UL) + b;                            \
		return x ^ (x >> ((i) + 1));                                    \
	}

DEAD_V4(0)
DEAD_V4(1)
DEAD_V4(2)
DEAD_V4(3)
DEAD_V4(4)
DEAD_V4(5)
DEAD_V4(6)
DEAD_V4(7)
