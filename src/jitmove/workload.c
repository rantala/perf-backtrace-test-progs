/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com> */

/* Move a JIT function or reuse its address for a second function. */

#define _GNU_SOURCE
#include <elf.h>
#include <errno.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

enum {
	JIT_CODE_LOAD = 0,
	JIT_CODE_MOVE = 1,
	JIT_CODE_DEBUG_INFO = 2,
	JIT_CODE_CLOSE = 3,
	JIT_CODE_UNWINDING_INFO = 4,
};

struct jit_header {
	uint32_t magic, version, size, elf_machine, reserved, pid;
	uint64_t timestamp, flags;
};

struct record_header {
	uint32_t type, size;
	uint64_t timestamp;
};

struct unwind_record {
	struct record_header header;
	uint64_t data_size, header_size, mapped_size;
};

struct load_record {
	struct record_header header;
	uint32_t pid, tid;
	uint64_t vma, address, code_size, code_index;
};

struct move_record {
	struct record_header header;
	uint32_t pid, tid;
	uint64_t vma, old_address, new_address, code_size, code_index;
};

struct debug_record {
	struct record_header header;
	uint64_t address, count;
};

struct debug_entry {
	uint64_t address;
	uint32_t line, discriminator;
};

_Static_assert(sizeof(struct jit_header) == 40, "jitdump header layout");
_Static_assert(sizeof(struct unwind_record) == 40, "jitdump unwind layout");
_Static_assert(sizeof(struct load_record) == 56, "jitdump load layout");
_Static_assert(sizeof(struct move_record) == 64, "jitdump move layout");
_Static_assert(sizeof(struct debug_record) == 32, "jitdump debug layout");
_Static_assert(sizeof(struct debug_entry) == 16, "jitdump debug entry layout");

extern const char jitmove_image[], jitmove_loop[], jitmove_code_end[];
extern const char jitreuse_image[], jitreuse_loop[], jitreuse_code_end[];
extern const char jitmove_eh_frame[], jitmove_eh_frame_hdr[], jitmove_image_end[];

typedef void (*jit_func)(uint64_t);

static void die(const char *operation)
{
	perror(operation);
	exit(EXIT_FAILURE);
}

static uint64_t timestamp(void)
{
	struct timespec now;

	if (clock_gettime(CLOCK_MONOTONIC, &now))
		die("clock_gettime");
	return (uint64_t) now.tv_sec * 1000000000 + now.tv_nsec;
}

static void emit(FILE *dump, const void *data, size_t size)
{
	if (fwrite(data, 1, size, dump) != size)
		die("write jitdump");
}

static void emit_debug(FILE *dump, uintptr_t start, size_t loop, size_t size, uint32_t line)
{
	const char file[] = "jitmove.pseudo";
	struct debug_entry entries[] = {
		{ start, line, 0 },
		{ start + loop, line + 1, 0 },
		{ start + size, line + 2, 0 },
	};
	size_t count = sizeof(entries) / sizeof(entries[0]);
	struct debug_record debug = {
		.header = { JIT_CODE_DEBUG_INFO,
			    sizeof(debug) + sizeof(entries) + count * sizeof(file), timestamp() },
		.address = start,
		.count = count,
	};

	emit(dump, &debug, sizeof(debug));
	for (size_t i = 0; i < count; i++) {
		emit(dump, &entries[i], sizeof(entries[i]));
		emit(dump, file, sizeof(file));
	}
}

static uint64_t emit_load(FILE *dump, const char *name, void *code, size_t size, uint64_t index)
{
	size_t len = strlen(name) + 1;
	struct load_record load = {
		.header = { JIT_CODE_LOAD, sizeof(load) + len + size, timestamp() },
		.pid = getpid(),
		.tid = gettid(),
		.vma = (uintptr_t) code,
		.address = (uintptr_t) code,
		.code_size = size,
		.code_index = index,
	};
	emit(dump, &load, sizeof(load));
	emit(dump, name, len);
	emit(dump, code, size);
	return load.header.timestamp;
}

static void *map_image(const void *image, size_t size)
{
	void *mapping = mmap(NULL, size, PROT_READ | PROT_WRITE,
			     MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);

	if (mapping == MAP_FAILED)
		die("mmap JIT code");
	memcpy(mapping, image, size);
	if (mprotect(mapping, size, PROT_READ | PROT_EXEC))
		die("mprotect JIT code");
	return mapping;
}

__attribute__((noinline))
static void jitmove_caller(jit_func code, unsigned long rounds)
{
	for (unsigned long i = 0; i < rounds; i++)
		code(8000000);
}

static void run_phase(const char *phase, jit_func code, size_t code_size,
		      unsigned long rounds, uint64_t load_time)
{
	uintptr_t start = (uintptr_t) code;

	printf("%s %#" PRIxPTR " %#" PRIxPTR, phase, start, start + code_size);
	if (load_time)
		printf(" %" PRIu64, load_time);
	putchar('\n');
	jitmove_caller(code, rounds);
}

static void reuse_address(FILE *dump, void *code, size_t image_size, unsigned long rounds)
{
	size_t size = (uintptr_t) jitreuse_code_end - (uintptr_t) jitreuse_image;
	size_t loop = (uintptr_t) jitreuse_loop - (uintptr_t) jitreuse_image;

	/* Replace the code and erase the old unwind information in place. */
	if (size > image_size) {
		fprintf(stderr, "Replacement JIT code exceeds the original image size\n");
		exit(EXIT_FAILURE);
	}
	if (mprotect(code, image_size, PROT_READ | PROT_WRITE))
		die("mprotect writable JIT code");
	memset(code, 0, image_size);
	memcpy(code, jitreuse_image, size);
	if (mprotect(code, image_size, PROT_READ | PROT_EXEC))
		die("mprotect executable JIT code");

	emit_debug(dump, (uintptr_t) code, loop, size, 20);
	uint64_t when = emit_load(dump, "jitreuse_spin", code, size, 2);
	run_phase("after", (jit_func) code, size, rounds, when);
}

static void move_address(FILE *dump, void *old_code, size_t code_size, size_t image_size,
			 unsigned long rounds)
{
	void *new_code = map_image(old_code, image_size);
	struct move_record move = {
		.header = { JIT_CODE_MOVE, sizeof(move), timestamp() },
		.pid = getpid(),
		.tid = gettid(),
		.vma = (uintptr_t) new_code,
		.old_address = (uintptr_t) old_code,
		.new_address = (uintptr_t) new_code,
		.code_size = code_size,
		.code_index = 1,
	};
	emit(dump, &move, sizeof(move));
	if (munmap(old_code, image_size))
		die("munmap old JIT code");
	run_phase("after", (jit_func) new_code, code_size, rounds, 0);
}

int main(int argc, char **argv)
{
	unsigned long rounds = 200;
	unsigned long header_extra = 0;
	int reuse = 0;
	int arg = 1;

	while (arg < argc && argv[arg][0] == '-') {
		if (!strcmp(argv[arg], "--reuse")) {
			reuse = 1;
			arg++;
		} else if (!strcmp(argv[arg], "--header-extra")) {
			char *end;

			if (++arg >= argc)
				goto usage;
			errno = 0;
			header_extra = strtoul(argv[arg], &end, 10);
			if (errno || *end || header_extra > 65536 ||
			    argv[arg][0] < '0' || argv[arg][0] > '9')
				goto usage;
			arg++;
		} else {
			goto usage;
		}
	}

	if (argc > arg + 1)
		goto usage;
	if (argc > arg) {
		char *end;

		errno = 0;
		rounds = strtoul(argv[arg], &end, 10);
		if (errno || *end || !rounds || argv[arg][0] < '0' || argv[arg][0] > '9')
			goto usage;
	}

	uint32_t pid = getpid();
	size_t code_size = (uintptr_t) jitmove_code_end - (uintptr_t) jitmove_image;
	size_t loop = (uintptr_t) jitmove_loop - (uintptr_t) jitmove_image;
	size_t image_size = (uintptr_t) jitmove_image_end - (uintptr_t) jitmove_image;
	size_t unwind_size = (uintptr_t) jitmove_image_end - (uintptr_t) jitmove_eh_frame;
	size_t header_size = (uintptr_t) jitmove_image_end - (uintptr_t) jitmove_eh_frame_hdr;
	char filename[32];

	snprintf(filename, sizeof(filename), "jit-%" PRIu32 ".dump", pid);
	FILE *dump = fopen(filename, "w+bx");
	if (!dump)
		die(filename);
	printf("pid %" PRIu32 "\n", pid);
	fflush(stdout);

	struct jit_header header = {
		.magic = 0x4a695444,
		.version = 1,
		.size = (uint32_t)(sizeof(header) + header_extra),
		.elf_machine = EM_X86_64,
		.pid = pid,
		.timestamp = timestamp(),
	};
	emit(dump, &header, sizeof(header));
	if (header_extra > 0) {
		unsigned char *pad = malloc(header_extra);

		if (!pad)
			die("malloc extended jitdump header");
		memset(pad, 0x5a, header_extra);
		emit(dump, pad, header_extra);
		free(pad);
	}
	if (fflush(dump))
		die("flush jitdump");
	/* The executable file mapping tells perf inject where to find the dump. */
	void *marker = mmap(NULL, header.size, PROT_READ | PROT_EXEC,
			    MAP_PRIVATE, fileno(dump), 0);
	if (marker == MAP_FAILED)
		die("mmap jitdump marker");

	void *old_code = map_image(jitmove_image, image_size);
	if (reuse)
		emit_debug(dump, (uintptr_t) old_code, loop, code_size, 10);
	struct unwind_record unwind = {
		.header = { JIT_CODE_UNWINDING_INFO, sizeof(unwind) + unwind_size, timestamp() },
		.data_size = unwind_size,
		.header_size = header_size,
		.mapped_size = unwind_size,
	};
	emit(dump, &unwind, sizeof(unwind));
	/* perf's genelf.c reads .eh_frame followed by .eh_frame_hdr. */
	emit(dump, jitmove_eh_frame, unwind_size);

	uint64_t when = emit_load(dump, "jitmove_spin", old_code, code_size, 1);
	run_phase("before", (jit_func) old_code, code_size, rounds, reuse ? when : 0);
	if (reuse)
		reuse_address(dump, old_code, image_size, rounds);
	else
		move_address(dump, old_code, code_size, image_size, rounds);

	struct record_header close = { JIT_CODE_CLOSE, sizeof(close), timestamp() };
	emit(dump, &close, sizeof(close));
	if (fclose(dump))
		die("close jitdump");
	return EXIT_SUCCESS;

usage:
	fprintf(stderr, "Usage: %s [--reuse] [--header-extra N] [positive-rounds-per-phase]\n", argv[0]);
	return EXIT_FAILURE;
}
