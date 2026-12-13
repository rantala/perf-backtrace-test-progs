// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>

static int scale_rounds(int argc, char **argv)
{
	char *end;
	long rounds;

	if (argc == 1)
		return 1;
	errno = 0;
	rounds = strtol(argv[1], &end, 10);
	if (argc != 2 || argv[1][0] < '1' || argv[1][0] > '9' || *end ||
	    errno || rounds < 1 || rounds > INT_MAX) {
		fprintf(stderr, "Usage: %s [positive-rounds]\n", argv[0]);
		exit(2);
	}
	return rounds;
}
