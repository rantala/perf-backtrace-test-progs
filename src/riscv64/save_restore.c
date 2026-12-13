// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

extern unsigned long spin(unsigned long n);

/* Keep n live across spin so -msave-restore saves s0 and ra via libgcc.
 * The helper returns through t0 (x5) before sampling starts in spin.
 */
unsigned long riscv_save_restore(unsigned long n)
{
	return spin(n) + n;
}
