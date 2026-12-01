// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/* The target body is sampled with both lazy and eager binding. */
unsigned long audit_target(unsigned long n)
{
	unsigned long sum = 0;

	for (unsigned long i = 0; i < n; i++)
		sum += i ^ (sum >> 3);
	return sum;
}
