// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * glibc x86-64 audit module. With lazy binding the loader's profiling
 * trampoline calls the PLT entry hook before each call to audit_target.
 */
#define _GNU_SOURCE
#include <link.h>
#include <string.h>

#define NOINLINE __attribute__((noinline))

static volatile unsigned long sink;

static NOINLINE void audit_plt_spin(unsigned long n)
{
	unsigned long sum = 0;

	for (unsigned long i = 0; i < n; i++)
		sum += i ^ (sum >> 3);
	sink = sum;
}

unsigned int la_version(unsigned int version)
{
	return version < LAV_CURRENT ? version : LAV_CURRENT;
}

unsigned int la_objopen(struct link_map *map, Lmid_t lmid, uintptr_t *cookie)
{
	const char *path = map->l_name;
	const char *slash = strrchr(path, '/');

	(void)lmid;
	(void)cookie;
	if (!path[0])
		return LA_FLG_BINDFROM;
	if (strcmp(slash ? slash + 1 : path, "libaudit-target.so") == 0)
		return LA_FLG_BINDTO;
	return 0;
}

uintptr_t la_symbind64(Elf64_Sym *sym, unsigned int ndx, uintptr_t *refcook,
		       uintptr_t *defcook, unsigned int *flags, const char *symname)
{
	(void)ndx;
	(void)refcook;
	(void)defcook;
	*flags |= LA_SYMB_NOPLTEXIT;
	if (strcmp(symname, "audit_target") != 0)
		*flags |= LA_SYMB_NOPLTENTER;
	return sym->st_value;
}

Elf64_Addr la_x86_64_gnu_pltenter(Elf64_Sym *sym, unsigned int ndx,
				uintptr_t *refcook, uintptr_t *defcook,
				La_x86_64_regs *regs, unsigned int *flags,
				const char *symname, long *framesizep)
{
	(void)ndx;
	(void)refcook;
	(void)defcook;
	(void)flags;
	(void)symname;
	(void)framesizep;
	audit_plt_spin(regs->lr_rdi);
	return sym->st_value;
}
