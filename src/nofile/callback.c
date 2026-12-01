// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/* libnofile-cb.so is loaded from a memfd. */

static volatile unsigned long sink;

__attribute__((noinline)) unsigned long nofile_cb_call(unsigned long (*fn)(unsigned long),
						       unsigned long n)
{
	sink = fn(n);
	return sink + 1;
}
