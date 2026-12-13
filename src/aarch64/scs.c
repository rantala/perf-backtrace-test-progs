// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

extern void scs_ra_only(void);

__attribute__((noinline)) void scs_leaf(void)
{
	for (unsigned long i = 0; i < 200000000; i++)
		__asm__ volatile("");
}

/* Clang spills LR on both stacks and describes the previous x18 in CFI. */
__attribute__((noinline)) void scs_clang(void)
{
	scs_ra_only();
}
