// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
static __thread unsigned int slot;

unsigned int tls_bump(void)
{
	slot += 1;
	return slot;
}
