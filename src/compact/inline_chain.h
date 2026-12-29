// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#ifndef COMPACT_INLINE_CHAIN_H
#define COMPACT_INLINE_CHAIN_H

unsigned long compact_leaf(unsigned long n);
unsigned long compact_v4_caller(unsigned long n);

static inline __attribute__((always_inline)) unsigned long compact_v4_inner(unsigned long n)
{
	return compact_leaf(n) + 3;
}

#endif
