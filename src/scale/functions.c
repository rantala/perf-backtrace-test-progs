// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#include <stdlib.h>

extern void (*const scale_functions[FUNCTIONS])(void);

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 1;

	for (int r = 0; r < rounds; r++)
		for (int i = 0; i < FUNCTIONS; i++)
			scale_functions[i]();
	return 0;
}
