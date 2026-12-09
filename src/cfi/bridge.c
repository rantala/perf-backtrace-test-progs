// SPDX-License-Identifier: MIT
extern unsigned long leaf(unsigned long n);

unsigned long bridge(unsigned long n)
{
	return leaf(n) + 1;
}
