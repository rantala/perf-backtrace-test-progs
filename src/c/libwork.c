// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/* Shared library: calls back into the executable, so chains cross DSOs. */
#include "work.h"

__attribute__((noinline)) unsigned long lib_inner(work_cb_t cb, unsigned long n)
{
	return cb(n) + 1;
}

__attribute__((noinline)) unsigned long lib_outer(work_cb_t cb, unsigned long n)
{
	return lib_inner(cb, n) + 1;
}
