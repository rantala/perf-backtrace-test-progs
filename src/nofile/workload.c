// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Callers whose code has no backing file. nofile_spin in the file-backed
 * libnofile.so is always the sampled leaf:
 *
 *   nofile_file:         main > nofile_file > nofile_mid > nofile_spin
 *   nofile_remap_mremap: main > nofile_remap_mremap > nofile_mid > nofile_spin,
 *                        after mremap() of an anonymous copy over the program text
 *   nofile_remap_fixed:  main > nofile_remap_fixed > nofile_mid > nofile_spin,
 *                        after mmap(MAP_FIXED | MAP_ANONYMOUS) over the program text
 *   nofile_memfd_dso:    main > nofile_memfd_dso > nofile_cb_call (dlopen()ed
 *                        from a memfd) > nofile_spin
 *   nofile_memfd_exec:   main > nofile_exec_child > nofile_mid > nofile_spin,
 *                        in a child that fexecve()s a memfd copy of the program
 *   nofile_memfd_exec_newid: the same with a changed GNU build ID in the copy,
 *                        so no file with the build ID of the code exists
 *
 * Without a scenario argument, each case runs all rounds before the next.
 * The remapping is permanent, so the remapping cases run last.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <elf.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/auxv.h>
#include <sys/mman.h>
#include <sys/sendfile.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define NOINLINE __attribute__((noinline))
#define ITERS 2000000

typedef unsigned long (*work_fn)(unsigned long);
typedef unsigned long (*cb_call_fn)(work_fn, unsigned long);

extern unsigned long nofile_spin(unsigned long n);
extern void nofile_remap_text(int use_mremap);

static volatile unsigned long sink;
static char exe_path[PATH_MAX];
static char bin_dir[PATH_MAX];
static cb_call_fn cb_call;
static int exe_fds[2] = { -1, -1 };

static void die(const char *operation)
{
	perror(operation);
	exit(EXIT_FAILURE);
}

/* Return a memfd with a copy of the file at path. */
static int memfd_copy(const char *path, const char *name)
{
	int in = open(path, O_RDONLY | O_CLOEXEC);
	int fd = memfd_create(name, MFD_CLOEXEC);
	struct stat st;
	off_t offset = 0;

	if (in < 0 || fd < 0 || fstat(in, &st))
		die(path);
	while (offset < st.st_size) {
		ssize_t n = sendfile(fd, in, &offset, st.st_size - offset);

		if (n <= 0)
			die("copy to memfd");
	}
	close(in);
	return fd;
}

/* Change the GNU build ID of the ELF file in fd. */
static void change_build_id(int fd)
{
	struct stat st;
	unsigned char *image;

	if (fstat(fd, &st))
		die("fstat memfd");
	image = mmap(NULL, st.st_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (image == MAP_FAILED)
		die("mmap memfd");

	const Elf64_Ehdr *eh = (const void *)image;
	const Elf64_Phdr *ph = (const void *)(image + eh->e_phoff);

	for (int i = 0; i < eh->e_phnum; i++) {
		size_t off = ph[i].p_offset, end = off + ph[i].p_filesz;

		while (ph[i].p_type == PT_NOTE && off + sizeof(Elf64_Nhdr) <= end) {
			const Elf64_Nhdr *nh = (const void *)(image + off);
			size_t name = off + sizeof(*nh);
			size_t desc = name + ((nh->n_namesz + 3) & ~3u);

			if (nh->n_type == NT_GNU_BUILD_ID && nh->n_namesz == 4 &&
			    memcmp(image + name, "GNU", 4) == 0 && nh->n_descsz) {
				image[desc] ^= 0xff;
				munmap(image, st.st_size);
				return;
			}
			off = desc + ((nh->n_descsz + 3) & ~3u);
		}
	}
	fprintf(stderr, "no GNU build ID note\n");
	exit(EXIT_FAILURE);
}

NOINLINE void nofile_mid(void)
{
	sink = nofile_spin(ITERS);
}

NOINLINE void nofile_file(void)
{
	nofile_mid();
	sink++;
}

NOINLINE void nofile_remap_mremap(void)
{
	nofile_remap_text(1);
	nofile_mid();
	sink++;
}

NOINLINE void nofile_remap_fixed(void)
{
	nofile_remap_text(0);
	nofile_mid();
	sink++;
}

NOINLINE void nofile_memfd_dso(void)
{
	if (!cb_call) {
		char path[PATH_MAX + 32];
		void *handle;

		snprintf(path, sizeof(path), "%s/libnofile-cb.so", bin_dir);
		int fd = memfd_copy(path, "libnofile-cb.so");

		snprintf(path, sizeof(path), "/proc/self/fd/%d", fd);
		handle = dlopen(path, RTLD_NOW);
		if (!handle || !(cb_call = (cb_call_fn)dlsym(handle, "nofile_cb_call"))) {
			fprintf(stderr, "%s\n", dlerror());
			exit(EXIT_FAILURE);
		}
		close(fd);
	}
	sink = cb_call(nofile_spin, ITERS);
	sink++;
}

NOINLINE void nofile_exec_child(void)
{
	nofile_mid();
	sink++;
}

static void memfd_exec(int new_id)
{
	int status;
	pid_t pid;

	if (exe_fds[new_id] < 0) {
		exe_fds[new_id] = memfd_copy(exe_path, "nofile");
		if (new_id)
			change_build_id(exe_fds[new_id]);
	}
	pid = fork();
	if (pid < 0)
		die("fork");
	if (pid == 0) {
		char *argv[] = { "nofile", "--exec-child", NULL };
		/* $ORIGIN of the memfd is /dev/fd, so name the library directory. */
		char env[PATH_MAX + 32];
		char *envp[] = { env, NULL };

		snprintf(env, sizeof(env), "LD_LIBRARY_PATH=%s", bin_dir);
		fexecve(exe_fds[new_id], argv, envp);
		_exit(127);
	}
	if (waitpid(pid, &status, 0) < 0 || !WIFEXITED(status) || WEXITSTATUS(status)) {
		fprintf(stderr, "memfd child failed\n");
		exit(EXIT_FAILURE);
	}
}

NOINLINE void nofile_memfd_exec(void)
{
	memfd_exec(0);
}

NOINLINE void nofile_memfd_exec_newid(void)
{
	memfd_exec(1);
}

int main(int argc, char **argv)
{
	static const struct {
		const char *name;
		void (*run)(void);
	} scenarios[] = {
		{ "nofile_file", nofile_file },
		{ "nofile_memfd_dso", nofile_memfd_dso },
		{ "nofile_memfd_exec", nofile_memfd_exec },
		{ "nofile_memfd_exec_newid", nofile_memfd_exec_newid },
		{ "nofile_remap_mremap", nofile_remap_mremap },
		{ "nofile_remap_fixed", nofile_remap_fixed },
	};
	const size_t count = sizeof(scenarios) / sizeof(scenarios[0]);
	size_t first = 0, end = count;
	long rounds = 40;
	char *tail = NULL;
	const char *execfn;

	if (argc == 2 && strcmp(argv[1], "--exec-child") == 0) {
		nofile_exec_child();
		return 0;
	}
	if (argc > 1)
		rounds = strtol(argv[1], &tail, 10);
	if (argc > 3 || (tail && *tail) || rounds < 1) {
		fprintf(stderr, "Usage: %s [rounds [scenario]]\n", argv[0]);
		return 2;
	}
	if (argc == 3) {
		while (first < count && strcmp(argv[2], scenarios[first].name) != 0)
			first++;
		if (first == count) {
			fprintf(stderr, "Unknown nofile scenario: %s\n", argv[2]);
			return 2;
		}
		end = first + 1;
	}
	execfn = (const char *)getauxval(AT_EXECFN);
	if (!execfn || !realpath(execfn, exe_path))
		die("resolve AT_EXECFN");
	strcpy(bin_dir, exe_path);
	*strrchr(bin_dir, '/') = '\0';

	for (size_t i = first; i < end; i++)
		for (long r = 0; r < rounds; r++)
			scenarios[i].run();
	return 0;
}
