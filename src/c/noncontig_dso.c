// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Shared library with a far executable section (.far_text at vaddr 0x200000),
 * creating a non-contiguous PT_LOAD gap between .text and .far_text.
 */
typedef unsigned long (*noncontig_cb_t)(unsigned long);

static volatile unsigned long sink;

__attribute__((noinline, section(".far_text")))
unsigned long noncontig_far_leaf(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

__attribute__((noinline))
unsigned long noncontig_outer(noncontig_cb_t cb, unsigned long n)
{
	return cb(n) + 1;
}
