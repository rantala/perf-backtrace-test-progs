// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#include "rounds.h"

extern void (*const scale_functions[FUNCTIONS])(void);

int main(int argc, char **argv)
{
	int rounds = scale_rounds(argc, argv);

	for (int r = 0; r < rounds; r++)
		for (int i = 0; i < FUNCTIONS; i++)
			scale_functions[i]();
	return 0;
}
