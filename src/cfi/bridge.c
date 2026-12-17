// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
extern unsigned long leaf(unsigned long n);

unsigned long bridge(unsigned long n)
{
	return leaf(n) + 1;
}
