// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Inline helpers compiled with Clang into a split unit without .debug_line.dwo.
 * DW_AT_call_file for these frames references the skeleton unit's file table.
 */
#ifndef DWP_CLANG_INLINE_H
#define DWP_CLANG_INLINE_H

unsigned long dwp_leaf(unsigned long n);

static inline __attribute__((always_inline)) unsigned long
dwp_inline_inner(unsigned long n)
{
	return dwp_leaf(n + 1) + 1;
}

static inline __attribute__((always_inline)) unsigned long
dwp_inline_outer(unsigned long n)
{
	return dwp_inline_inner(n + 1) + 1;
}

#endif
