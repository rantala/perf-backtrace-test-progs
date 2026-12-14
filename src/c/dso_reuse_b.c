// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/* Second DSO loaded at the same VA after dlclose (large 256-byte frame in reuse_entry_b). */

static volatile unsigned long sink;

__attribute__((noinline)) unsigned long reuse_spin_b(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += (i * 3) ^ (s >> 2);
	sink = s;
	return s;
}

__attribute__((noinline)) unsigned long reuse_entry_b(unsigned long n)
{
	volatile unsigned char pad[256];

	pad[0] = (unsigned char)n;
	pad[255] = (unsigned char)(n >> 8);
	return reuse_spin_b(n) + pad[0] + pad[255];
}
