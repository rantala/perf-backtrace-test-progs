// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * AArch64 PAC B-key and FEAT_PAuth_LR (DW_CFA_AARCH64_negate_ra_state_with_pc)
 * standalone edge fixture (paired with src/aarch64/pac_pc.S).
 * Built with -mbranch-protection=pac-ret+b-key so Clang emits a "zRB" CIE
 * augmentation plus DW_CFA_AARCH64_negate_ra_state (0x2d), while pac_pc_fn
 * emits opcode 0x2c (DW_CFA_AARCH64_negate_ra_state_with_pc).
 */

__attribute__((noinline)) void pac_leaf(void)
{
	__asm__ volatile("");
}

__attribute__((noinline)) int pac_bkey_fn(void)
{
	pac_leaf();
	return 1;
}

extern void pac_pc_fn(void);

void _start(void)
{
	int ok = pac_bkey_fn();

	pac_pc_fn();
	register long x0 __asm__("x0") = (ok == 1) ? 0 : 1;
	register long x8 __asm__("x8") = 93;
	__asm__ volatile("svc #0" :: "r"(x0), "r"(x8) : "memory");
	__builtin_unreachable();
}
