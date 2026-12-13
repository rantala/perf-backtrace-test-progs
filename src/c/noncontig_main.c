// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Non-contiguous PT_LOAD DSO workload. Maps an independent page into the
 * virtual gap between libnoncontig.so's near and far RX PT_LOAD segments,
 * then runs main > noncontig_outer (near) > noncontig_cb (exe) >
 * noncontig_far_leaf (far).
 */
#define _GNU_SOURCE
#include <link.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

extern unsigned long noncontig_far_leaf(unsigned long n);
extern unsigned long noncontig_outer(unsigned long (*cb)(unsigned long), unsigned long n);

static volatile unsigned long sink;
static unsigned long iters = 2000000;

__attribute__((noinline))
static unsigned long noncontig_cb(unsigned long n)
{
	return noncontig_far_leaf(n) + 1;
}

struct hole_info {
	uintptr_t lo;
	uintptr_t hi;
	int found;
};

static int find_gap(struct dl_phdr_info *info, size_t size, void *data)
{
	struct hole_info *h = data;
	uintptr_t prev_end = 0;

	(void)size;
	if (!info->dlpi_name || !strstr(info->dlpi_name, "libnoncontig.so"))
		return 0;
	for (int i = 0; i < info->dlpi_phnum; i++) {
		const ElfW(Phdr) *p = &info->dlpi_phdr[i];
		if (p->p_type != PT_LOAD)
			continue;
		uintptr_t seg_lo = (info->dlpi_addr + p->p_vaddr) & ~(uintptr_t)4095;
		uintptr_t seg_hi = (info->dlpi_addr + p->p_vaddr + p->p_memsz + 4095) &
				   ~(uintptr_t)4095;
		if (prev_end && seg_lo > prev_end + 8192) {
			h->lo = prev_end + 4096;
			h->hi = seg_lo - 4096;
			h->found = 1;
			return 1;
		}
		if (seg_hi > prev_end)
			prev_end = seg_hi;
	}
	return 0;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	struct hole_info h = { 0 };

	dl_iterate_phdr(find_gap, &h);
	if (!h.found) {
		fprintf(stderr, "no PT_LOAD gap found in libnoncontig.so\n");
		return 1;
	}
	void *gap = mmap((void *)h.lo, 4096, PROT_READ | PROT_WRITE,
			 MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0);
	if (gap == MAP_FAILED) {
		perror("mmap gap");
		return 1;
	}
	*(volatile unsigned char *)gap = 0x5a;
	for (int r = 0; r < rounds; r++)
		sink = noncontig_outer(noncontig_cb, iters);
	munmap(gap, 4096);
	return 0;
}
