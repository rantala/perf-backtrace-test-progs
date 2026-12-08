// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
static volatile unsigned long sink;

static inline __attribute__((always_inline)) unsigned long spin(unsigned long seed)
{
	for (unsigned long i = 0; i < 2000000; i++)
		seed += i ^ (seed >> 3);
	return seed;
}

__attribute__((constructor)) static void plugin_ctor(void)
{
	sink = spin(1);
}

__attribute__((destructor)) static void plugin_dtor(void)
{
	sink = spin(2);
}
