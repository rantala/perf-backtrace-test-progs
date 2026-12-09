// SPDX-License-Identifier: MIT
unsigned long leaf(unsigned long n)
{
	unsigned long sum = 0;

	for (unsigned long i = 0; i < n; i++)
		sum += i ^ (sum >> 3);
	return sum;
}
