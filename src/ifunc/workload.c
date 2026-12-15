// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * GNU IFUNC resolver sampled under the dynamic loader. Each round dlopen()s
 * libifunc-user.so, calls ifunc_user_entry() and dlclose()s it, so every
 * round binds ifunc_target (from libifunc-impl.so) afresh:
 *   ifunc_lazy:  main > ifunc_round > ifunc_user_entry > [PLT] >
 *                _dl_runtime_resolve_* > _dl_fixup > ifunc_resolver > ifunc_spin
 *   ifunc_eager: main > ifunc_round > dlopen > ... > _dl_relocate_object >
 *                ifunc_resolver > ifunc_spin
 *
 * perf names the ifunc_resolver frame ifunc_target, the IFUNC symbol whose
 * value is the resolver's address.
 *
 * With RTLD_LAZY the first call jumps from the PLT into the loader's lazy
 * binding trampoline, which realigns the stack to save the vector registers.
 * With RTLD_NOW (the control) the resolver runs inside dlopen(). The
 * workload checks when each resolution happens. LD_BIND_NOW must be unset.
 */
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern unsigned long ifunc_resolutions(void);
static volatile unsigned long sink;

__attribute__((noinline)) static int ifunc_round(int lazy)
{
	unsigned long before = ifunc_resolutions();
	unsigned long (*entry)(unsigned long);
	void *h = dlopen("libifunc-user.so", lazy ? RTLD_LAZY : RTLD_NOW);

	if (!h) {
		fprintf(stderr, "dlopen: %s\n", dlerror());
		return 0;
	}
	if (ifunc_resolutions() != before + !lazy) {
		fprintf(stderr, "%s binding resolved %lu times in dlopen\n",
			lazy ? "lazy" : "eager", ifunc_resolutions() - before);
		return 0;
	}
	entry = (unsigned long (*)(unsigned long))dlsym(h, "ifunc_user_entry");
	if (!entry) {
		fprintf(stderr, "dlsym: %s\n", dlerror());
		return 0;
	}
	sink += entry(1);
	dlclose(h);
	return ifunc_resolutions() == before + 1;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	int lazy = 1, eager = 1;

	if (argc > 3) {
		fprintf(stderr, "Usage: %s [rounds [ifunc_lazy|ifunc_eager]]\n", argv[0]);
		return 2;
	}
	if (argc == 3) {
		lazy = strcmp(argv[2], "ifunc_lazy") == 0;
		eager = strcmp(argv[2], "ifunc_eager") == 0;
		if (!lazy && !eager) {
			fprintf(stderr, "Unknown scenario: %s\n", argv[2]);
			return 2;
		}
	}
	if (lazy && getenv("LD_BIND_NOW")) {
		fprintf(stderr, "ifunc_lazy needs LD_BIND_NOW unset\n");
		return 2;
	}
	for (int r = 0; r < rounds; r++) {
		if ((lazy && !ifunc_round(1)) || (eager && !ifunc_round(0))) {
			fprintf(stderr, "round %d: unexpected IFUNC resolution count\n", r);
			return 1;
		}
	}
	return 0;
}
