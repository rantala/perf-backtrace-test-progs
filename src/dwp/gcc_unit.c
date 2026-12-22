// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * GCC split-DWARF unit for dwp-mixed. GCC emits a .debug_line.dwo table for
 * this split unit, so a .dwp package built from gcc_unit.dwo and Clang's
 * clang_unit.dwo has a .debug_line.dwo section that only GCC contributed to.
 */

static volatile unsigned long dwp_sink;

__attribute__((noinline)) unsigned long dwp_leaf(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++) s += i ^ (s >> 3);
	dwp_sink = s;
	return s;
}
