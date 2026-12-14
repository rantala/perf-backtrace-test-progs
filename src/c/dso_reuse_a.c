// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/* First DSO loaded at a reusable VA (small 32-byte frame in reuse_entry_a). */

static volatile unsigned long sink;

__attribute__((noinline)) unsigned long reuse_spin_a(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

__attribute__((noinline)) unsigned long reuse_entry_a(unsigned long n)
{
	volatile unsigned char pad[32];

	pad[0] = (unsigned char)n;
	return reuse_spin_a(n) + pad[0];
}
