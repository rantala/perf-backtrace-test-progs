// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include "work.h"

static unsigned long spin(unsigned long seed)
{
	for (unsigned long i = 0; i < 50000; i++)
		seed += i ^ (seed >> 3);
	return seed;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 1;

	for (int r = 0; r < rounds; r++) {
		for (int i = 0; i < 10000; i++) {
			const char *name = i % 2 ? "libplugin-a.so" : "libplugin-b.so";
			void *handle = dlopen(name, RTLD_NOW | RTLD_LOCAL);
			unsigned long (*run)(work_cb_t, unsigned long);

			if (!handle)
				goto fail;
			run = dlsym(handle, "plugin_run");
			if (!run)
				goto fail;
			run(spin, i);
			if (dlclose(handle))
				goto fail;
		}
	}
	return 0;

fail:
	fprintf(stderr, "%s\n", dlerror());
	return 1;
}
