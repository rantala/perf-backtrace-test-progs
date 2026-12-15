// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * libifunc-impl.so: ifunc_target is a GNU indirect function whose resolver
 * spins on every call. The resolver runs while the dynamic loader binds a
 * reference to ifunc_target, so its callers are loader frames (see
 * src/ifunc/workload.c).
 */
#define HIDDEN __attribute__((visibility("hidden")))
#define NOINLINE __attribute__((noinline, noipa))

static volatile unsigned long sink;
static unsigned long resolutions;

/* Hidden, so the resolver calls it directly and not through the PLT. */
HIDDEN NOINLINE unsigned long ifunc_spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

static unsigned long ifunc_impl(unsigned long n)
{
	return n + 1;
}

HIDDEN NOINLINE void *ifunc_resolver(void)
{
	resolutions++;
	ifunc_spin(2000000);
	return (void *)ifunc_impl;
}

unsigned long ifunc_target(unsigned long n) __attribute__((ifunc("ifunc_resolver")));

unsigned long ifunc_resolutions(void)
{
	return resolutions;
}
