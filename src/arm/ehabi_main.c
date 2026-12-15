// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Driver for the EHABI cases in src/arm/ehabi.S, built without a libc.
 * Each scenario ehabi_vsave, ehabi_fstmfdx, ehabi_setfp, ehabi_bigpad,
 * ehabi_long and ehabi_generic has the chain spin > <scenario> > main.
 * Without a scenario argument, the program runs all of them.
 */
#define NOINLINE __attribute__((noinline))

static volatile unsigned long sink;

NOINLINE void spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
}

void ehabi_vsave(unsigned long n);
void ehabi_fstmfdx(unsigned long n);
void ehabi_setfp(unsigned long n);
void ehabi_bigpad(unsigned long n);
void ehabi_long(unsigned long n);
void ehabi_generic(unsigned long n);

static int streq(const char *a, const char *b)
{
	while (*a && *a == *b)
		a++, b++;
	return *a == *b;
}

int main(int argc, char **argv)
{
	static const struct {
		const char *name;
		void (*run)(unsigned long);
	} scenarios[] = {
		{ "ehabi_vsave", ehabi_vsave },
		{ "ehabi_fstmfdx", ehabi_fstmfdx },
		{ "ehabi_setfp", ehabi_setfp },
		{ "ehabi_bigpad", ehabi_bigpad },
		{ "ehabi_long", ehabi_long },
		{ "ehabi_generic", ehabi_generic },
	};
	const unsigned int count = sizeof(scenarios) / sizeof(scenarios[0]);
	unsigned int first = 0, end = count;
	int rounds = 0;

	for (const char *p = argc > 1 ? argv[1] : "40"; *p >= '0' && *p <= '9'; p++)
		rounds = rounds * 10 + (*p - '0');
	if (argc > 2) {
		while (first < count && !streq(argv[2], scenarios[first].name))
			first++;
		if (first == count)
			return 2;
		end = first + 1;
	}
	for (int r = 0; r < rounds; r++) {
		for (unsigned int i = first; i < end; i++)
			scenarios[i].run(2000000);
	}
	return 0;
}
