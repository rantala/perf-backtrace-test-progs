// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * libnofile.so stays file-backed. It holds the sampled leaf and moves the
 * main program's text into anonymous memory, which the program itself
 * cannot do while it executes that text.
 */
#define _GNU_SOURCE
#include <link.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

#define NOINLINE __attribute__((noinline))

struct range {
	uintptr_t start, end;
};

NOINLINE unsigned long nofile_spin(unsigned long n)
{
	unsigned long sum = 0;

	for (unsigned long i = 0; i < n; i++)
		sum += i ^ (sum >> 3);
	return sum;
}

static int main_text(struct dl_phdr_info *info, size_t size, void *data)
{
	uintptr_t page = (uintptr_t)sysconf(_SC_PAGESIZE);
	struct range *text = data;

	(void)size;
	/* The main program is the first object reported. */
	for (int i = 0; i < info->dlpi_phnum; i++) {
		const ElfW(Phdr) *ph = &info->dlpi_phdr[i];

		if (ph->p_type == PT_LOAD && (ph->p_flags & PF_X)) {
			uintptr_t start = info->dlpi_addr + ph->p_vaddr;

			text->start = start & ~(page - 1);
			text->end = (start + ph->p_memsz + page - 1) & ~(page - 1);
			break;
		}
	}
	return 1;
}

static void die(const char *operation)
{
	perror(operation);
	exit(EXIT_FAILURE);
}

/* Replace the main program's text with an anonymous copy at the same address. */
void nofile_remap_text(int use_mremap)
{
	struct range text = { 0, 0 };
	size_t len;
	void *copy;

	dl_iterate_phdr(main_text, &text);
	if (text.start == text.end) {
		fprintf(stderr, "main program text not found\n");
		exit(EXIT_FAILURE);
	}
	len = text.end - text.start;
	copy = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	if (copy == MAP_FAILED)
		die("mmap copy");
	memcpy(copy, (void *)text.start, len);
	if (use_mremap) {
		if (mprotect(copy, len, PROT_READ | PROT_EXEC))
			die("mprotect copy");
		if (mremap(copy, len, len, MREMAP_MAYMOVE | MREMAP_FIXED,
			   (void *)text.start) == MAP_FAILED)
			die("mremap text");
		return;
	}
	if (mmap((void *)text.start, len, PROT_READ | PROT_WRITE,
		 MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0) == MAP_FAILED)
		die("mmap text");
	memcpy((void *)text.start, copy, len);
	if (mprotect((void *)text.start, len, PROT_READ | PROT_EXEC))
		die("mprotect text");
	munmap(copy, len);
}
