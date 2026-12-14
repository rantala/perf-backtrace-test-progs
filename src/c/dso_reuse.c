// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Load libreuse-a.so, spin inside reuse_entry_a (small frame), dlclose it,
 * then load libreuse-b.so (large frame) at the same virtual address and spin
 * inside reuse_entry_b. Exercises DSO cache invalidation when a new ELF file
 * is mapped at the exact same base address as a previously unloaded DSO.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <libgen.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static volatile unsigned long sink;
typedef unsigned long (*entry_fn)(unsigned long);

static unsigned long dso_base(void *sym)
{
	Dl_info info;

	if (!dladdr(sym, &info))
		return 0;
	return (unsigned long)info.dli_fbase;
}

__attribute__((noinline, noipa)) unsigned long run_phase(
	const char *path, const char *sym, unsigned long iters, unsigned long *base_out)
{
	void *h = dlopen(path, RTLD_NOW | RTLD_LOCAL);

	if (!h) {
		fprintf(stderr, "dlopen %s: %s\n", path, dlerror());
		exit(1);
	}
	entry_fn fn = (entry_fn)dlsym(h, sym);
	if (!fn) {
		fprintf(stderr, "dlsym %s: %s\n", sym, dlerror());
		dlclose(h);
		exit(1);
	}
	*base_out = dso_base((void *)fn);
	unsigned long r = fn(iters);

	if (dlclose(h) != 0) {
		fprintf(stderr, "dlclose %s: %s\n", path, dlerror());
		exit(1);
	}
	return r;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 25;
	unsigned long iters = 1500000UL;
	char exe[PATH_MAX];
	Dl_info self_info;

	/* Resolve our own executable path via dladdr(main) so LOADER=1
	 * (ld-linux-x86-64.so.2 bin/dso-reuse) still locates sibling DSOs. */
	if (dladdr((void *)main, &self_info) && self_info.dli_fname && self_info.dli_fname[0]) {
		if (!realpath(self_info.dli_fname, exe)) {
			strncpy(exe, self_info.dli_fname, sizeof(exe) - 1);
			exe[sizeof(exe) - 1] = '\0';
		}
	} else if (argc > 0 && argv[0] && argv[0][0]) {
		if (!realpath(argv[0], exe)) {
			strncpy(exe, argv[0], sizeof(exe) - 1);
			exe[sizeof(exe) - 1] = '\0';
		}
	} else {
		fprintf(stderr, "dso-reuse: cannot locate executable directory\n");
		return 1;
	}
	const char *dir = dirname(exe);

	char lib_a[PATH_MAX], lib_b[PATH_MAX];
	if (snprintf(lib_a, sizeof(lib_a), "%s/libreuse-a.so", dir) >= (int)sizeof(lib_a) ||
	    snprintf(lib_b, sizeof(lib_b), "%s/libreuse-b.so", dir) >= (int)sizeof(lib_b)) {
		fprintf(stderr, "path too long\n");
		return 1;
	}

	int same_va = 0;
	unsigned long last_a = 0, last_b = 0;
	for (int r = 0; r < rounds; r++) {
		unsigned long base_a = 0, base_b = 0;

		sink ^= run_phase(lib_a, "reuse_entry_a", iters, &base_a);
		sink ^= run_phase(lib_b, "reuse_entry_b", iters, &base_b);
		last_a = base_a;
		last_b = base_b;
		if (base_a != 0 && base_a == base_b)
			same_va++;
	}
	if (same_va != rounds) {
		fprintf(stderr, "dso-reuse: expected VA collision in all %d rounds, got %d (last %#lx vs %#lx)\n",
			rounds, same_va, last_a, last_b);
		return 1;
	}
	return (int)(sink & 0);
}
