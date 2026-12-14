// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * AArch64 large stack frame (>= 40 KiB) fixture, modeled on libunwind's
 * aarch64-test-frame-size. Forces a multi-byte ULEB128 DW_CFA_def_cfa_offset
 * (>= 40960) across a call to bigframe_leaf().
 */
#include <stdint.h>

static volatile uint64_t sink;

__attribute__((noinline)) uint64_t bigframe_leaf(const volatile uint8_t *p, uint64_t n)
{
	uint64_t s = p[0] + p[n - 1];

	for (uint64_t i = 0; i < 20000000; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

__attribute__((noinline)) uint64_t bigframe_outer(uint64_t seed)
{
	volatile uint8_t buf[40960];

	buf[0] = (uint8_t)seed;
	buf[sizeof(buf) - 1] = (uint8_t)(seed >> 8);
	return bigframe_leaf(buf, sizeof(buf)) + buf[0] + buf[sizeof(buf) - 1];
}

void _start(void)
{
	uint64_t r = bigframe_outer(0x1234);
	register long x0 __asm__("x0") = (r == 0) ? 1 : 0;
	register long x8 __asm__("x8") = 93;

	__asm__ volatile("svc #0" :: "r"(x0), "r"(x8) : "memory");
	__builtin_unreachable();
}
