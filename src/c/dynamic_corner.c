// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Dynamic mapping and loader corner cases (x86-64):
 *
 *   jit_fp:       main > scenario_jit_fp > [anon mmap stub with FP] > spin
 *   jit_nofp:     main > scenario_jit_nofp > [anon mmap stub without FP] > spin
 *   unlinked_dso: main > scenario_unlinked_dso > plugin_run (deleted .so) > dl_cb > spin
 *   same_basename: plugin_run in plugins/{a,b}/libplugin.so, mapped simultaneously
 *   dlmopen:      main > scenario_dlmopen > plugin_run (LM_ID_NEWLM) > plugin_b_inner > dl_cb > spin
 *   newline_dso, plain_dso: main > scenario_newline_dso > plugin_run > dl_cb > spin
 *   The runner supplies a directory to keep the DSO at its recorded path
 *   for replay. Only the name differs between the two runs.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <libgen.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/auxv.h>
#include <sys/mman.h>
#include <unistd.h>
#include "work.h"

#define NOINLINE __attribute__((noinline))

static volatile unsigned long sink;
static unsigned long iters = 2000000;
static char exe_dir[PATH_MAX];

NOINLINE unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

typedef unsigned long (*jit_tramp_t)(work_cb_t fn, unsigned long n);

static jit_tramp_t make_jit_stub(const unsigned char *code, size_t len)
{
	void *p = mmap(NULL, 4096, PROT_READ | PROT_WRITE,
		       MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);

	if (p == MAP_FAILED) {
		perror("mmap");
		exit(1);
	}
	memcpy(p, code, len);
	if (mprotect(p, 4096, PROT_READ | PROT_EXEC)) {
		perror("mprotect");
		exit(1);
	}
	return (jit_tramp_t)p;
}

/*
 * x86-64 SysV ABI: rdi = fn, rsi = n.
 * With frame pointer:
 *   push %rbp; mov %rsp, %rbp; mov %rdi, %rax; mov %rsi, %rdi; call *%rax; pop %rbp; ret
 */
static const unsigned char jit_fp_code[] = {
	0x55,			/* push %rbp */
	0x48, 0x89, 0xe5,	/* mov %rsp, %rbp */
	0x48, 0x89, 0xf8,	/* mov %rdi, %rax */
	0x48, 0x89, 0xf7,	/* mov %rsi, %rdi */
	0xff, 0xd0,		/* call *%rax */
	0x5d,			/* pop %rbp */
	0xc3,			/* ret */
};

/*
 * Without frame pointer (16-byte stack alignment before call):
 *   sub $8, %rsp; mov %rdi, %rax; mov %rsi, %rdi; call *%rax; add $8, %rsp; ret
 */
static const unsigned char jit_nofp_code[] = {
	0x48, 0x83, 0xec, 0x08,	/* sub $8, %rsp */
	0x48, 0x89, 0xf8,	/* mov %rdi, %rax */
	0x48, 0x89, 0xf7,	/* mov %rsi, %rdi */
	0xff, 0xd0,		/* call *%rax */
	0x48, 0x83, 0xc4, 0x08,	/* add $8, %rsp */
	0xc3,			/* ret */
};

static jit_tramp_t jit_fp_fn;
static jit_tramp_t jit_nofp_fn;

NOINLINE void scenario_jit_fp(void)
{
	sink = jit_fp_fn(spin, iters);
}

NOINLINE void scenario_jit_nofp(void)
{
	sink = jit_nofp_fn(spin, iters);
}

static NOINLINE unsigned long dl_cb(unsigned long n)
{
	return spin(n) + 1;	/* Keep the callback frame. */
}

static void copy_file(const char *src, int dst_fd)
{
	char buf[8192];
	int src_fd = open(src, O_RDONLY);
	ssize_t n;

	if (src_fd < 0) {
		perror(src);
		exit(1);
	}
	while ((n = read(src_fd, buf, sizeof(buf))) > 0) {
		ssize_t off = 0;

		while (off < n) {
			ssize_t w = write(dst_fd, buf + off, (size_t)(n - off));

			if (w < 0) {
				perror("write");
				exit(1);
			}
			off += w;
		}
	}
	if (n < 0) {
		perror("read");
		exit(1);
	}
	close(src_fd);
}

NOINLINE void scenario_unlinked_dso(void)
{
	char src[PATH_MAX + 32], tmp[] = "/tmp/perf-unlinked-XXXXXX";
	unsigned long (*run)(work_cb_t cb, unsigned long n);
	int fd = mkstemp(tmp);
	void *h;

	if (fd < 0) {
		perror("mkstemp");
		exit(1);
	}
	snprintf(src, sizeof(src), "%s/libplugin-a.so", exe_dir);
	copy_file(src, fd);
	close(fd);

	h = dlopen(tmp, RTLD_NOW | RTLD_LOCAL);
	if (!h) {
		fprintf(stderr, "dlopen(%s): %s\n", tmp, dlerror());
		unlink(tmp);
		exit(1);
	}
	/* Unlink while mapped so /proc/self/maps shows "(deleted)". */
	unlink(tmp);

	run = (unsigned long (*)(work_cb_t, unsigned long))dlsym(h, "plugin_run");
	if (!run) {
		fprintf(stderr, "dlsym: %s\n", dlerror());
		exit(1);
	}
	sink = run(dl_cb, iters);
	dlclose(h);
}

NOINLINE void scenario_dlmopen(void)
{
	char path[PATH_MAX + 32];
	unsigned long (*run)(work_cb_t cb, unsigned long n);
	void *h;

	snprintf(path, sizeof(path), "%s/libplugin-b.so", exe_dir);
	h = dlmopen(LM_ID_NEWLM, path, RTLD_NOW | RTLD_LOCAL);
	if (!h) {
		fprintf(stderr, "dlmopen(%s): %s\n", path, dlerror());
		exit(1);
	}
	run = (unsigned long (*)(work_cb_t, unsigned long))dlsym(h, "plugin_run");
	if (!run) {
		fprintf(stderr, "dlsym: %s\n", dlerror());
		exit(1);
	}
	sink = run(dl_cb, iters);
	dlclose(h);
}

NOINLINE void scenario_same_basename(void)
{
	void *handles[2];
	unsigned long (*runs[2])(work_cb_t, unsigned long);
	char path[PATH_MAX + 32];

	for (int i = 0; i < 2; i++) {
		snprintf(path, sizeof(path), "%s/plugins/%c/libplugin.so", exe_dir, 'a' + i);
		handles[i] = dlopen(path, RTLD_NOW | RTLD_LOCAL);
		if (!handles[i] || !(runs[i] = dlsym(handles[i], "plugin_run"))) {
			fprintf(stderr, "%s: %s\n", path, dlerror());
			exit(1);
		}
	}
	for (int i = 0; i < 2; i++)
		sink = runs[i](dl_cb, iters);
	for (int i = 0; i < 2; i++)
		dlclose(handles[i]);
}

NOINLINE void scenario_newline_dso(int rounds, const char *name, const char *keep_dir)
{
	char src[PATH_MAX + 32], tmp[] = "/tmp/perf-nl-XXXXXX", path[PATH_MAX];
	const char *dir = keep_dir ? keep_dir : mkdtemp(tmp);
	unsigned long (*run)(work_cb_t cb, unsigned long n);
	int fd;
	void *h;

	if (!dir) {
		perror("mkdtemp");
		exit(1);
	}
	snprintf(src, sizeof(src), "%s/libplugin-a.so", exe_dir);
	if (snprintf(path, sizeof(path), "%s/%s", dir, name) >= (int)sizeof(path)) {
		fprintf(stderr, "DSO path too long\n");
		exit(1);
	}
	fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0755);
	if (fd < 0) {
		perror(path);
		if (!keep_dir)
			rmdir(dir);
		exit(1);
	}
	copy_file(src, fd);
	close(fd);

	h = dlopen(path, RTLD_NOW | RTLD_LOCAL);
	if (!h) {
		fprintf(stderr, "dlopen(newline dso): %s\n", dlerror());
		unlink(path);
		if (!keep_dir)
			rmdir(dir);
		exit(1);
	}
	run = (unsigned long (*)(work_cb_t, unsigned long))dlsym(h, "plugin_run");
	if (!run) {
		fprintf(stderr, "dlsym: %s\n", dlerror());
		dlclose(h);
		unlink(path);
		if (!keep_dir)
			rmdir(dir);
		exit(1);
	}
	for (int r = 0; r < rounds; r++)
		sink = run(dl_cb, iters);
	dlclose(h);
	if (!keep_dir) {
		unlink(path);
		rmdir(dir);
	}
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	const char *scenario = argc > 2 ? argv[2] : NULL;
	/* With an explicit loader, /proc/self/exe refers to the loader. */
	const char *execfn = (const char *)getauxval(AT_EXECFN);
	char self[PATH_MAX];

	if (argc > 4) {
		fprintf(stderr, "Usage: %s [rounds [jit_fp|jit_nofp|newline_dso|plain_dso [directory]]]\n", argv[0]);
		return 2;
	}
	if (!execfn) {
		fprintf(stderr, "AT_EXECFN is missing\n");
		return 1;
	}
	if (!realpath(execfn, self)) {
		perror(execfn);
		return 1;
	}
	snprintf(exe_dir, sizeof(exe_dir), "%s", dirname(self));

	if (scenario) {
		const char *name;

		if (!strcmp(scenario, "jit_fp") || !strcmp(scenario, "jit_nofp")) {
			int fp = !strcmp(scenario, "jit_fp");

			if (argc == 4) {
				fprintf(stderr, "Usage: %s [rounds [jit_fp|jit_nofp|newline_dso|plain_dso [directory]]]\n", argv[0]);
				return 2;
			}
			if (fp) {
				jit_fp_fn = make_jit_stub(jit_fp_code, sizeof(jit_fp_code));
				for (int r = 0; r < rounds; r++)
					scenario_jit_fp();
				munmap((void *)jit_fp_fn, 4096);
			} else {
				jit_nofp_fn = make_jit_stub(jit_nofp_code, sizeof(jit_nofp_code));
				for (int r = 0; r < rounds; r++)
					scenario_jit_nofp();
				munmap((void *)jit_nofp_fn, 4096);
			}
			return 0;
		}
		if (!strcmp(scenario, "newline_dso"))
			name = "lib plugin\nname.so";
		else if (!strcmp(scenario, "plain_dso"))
			name = "libplugin.so";
		else {
			fprintf(stderr, "Unknown scenario: %s\n", scenario);
			return 2;
		}
		scenario_newline_dso(rounds, name, argc == 4 ? argv[3] : NULL);
		return 0;
	}

	jit_fp_fn = make_jit_stub(jit_fp_code, sizeof(jit_fp_code));
	jit_nofp_fn = make_jit_stub(jit_nofp_code, sizeof(jit_nofp_code));

	for (int r = 0; r < rounds; r++) {
		scenario_jit_fp();
		scenario_jit_nofp();
		scenario_unlinked_dso();
		scenario_dlmopen();
		scenario_same_basename();
	}

	munmap((void *)jit_fp_fn, 4096);
	munmap((void *)jit_nofp_fn, 4096);
	return 0;
}
