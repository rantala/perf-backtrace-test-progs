// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * dlopen()ed by corner.c, built twice. libplugin-a.so and libplugin-b.so are
 * loaded and unloaded alternately, normally at the same address, and have
 * different code and CFI at the same offsets. A stale unwind info cache keyed
 * by address gives wrong chains for one of them.
 */
#include "work.h"

#define NOINLINE __attribute__((noinline))

#ifdef PLUGIN_A
unsigned long plugin_run(work_cb_t cb, unsigned long n)
{
	volatile char pad[3000];

	pad[0] = 1;
	pad[sizeof(pad) - 1] = 2;
	return cb(n) + pad[0] + pad[sizeof(pad) - 1];
}
#else
static NOINLINE unsigned long plugin_b_inner(work_cb_t cb, unsigned long n)
{
	return cb(n) + 2;
}

unsigned long plugin_run(work_cb_t cb, unsigned long n)
{
	return plugin_b_inner(cb, n) + 1;
}
#endif
