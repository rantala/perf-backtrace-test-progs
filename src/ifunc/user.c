// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * libifunc-user.so, linked with -z lazy: the call to ifunc_target goes through
 * a PLT slot that the loader binds on first use.
 */
extern unsigned long ifunc_target(unsigned long n);

__attribute__((noinline)) unsigned long ifunc_user_entry(unsigned long n)
{
	return ifunc_target(n) + 1;
}
