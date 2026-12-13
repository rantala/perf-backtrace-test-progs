// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Capture a live register + stack snapshot from a child process and unwind it
 * directly through elfutils's libdwfl_stacktrace API
 * (dwflst_sample_getframes), printing each frame's unwound source.
 *
 * Also supports --boundary-check: locates the exact saved return-address slot
 * of frame #0 (caller SP - 8), verifies a positive control with all 8 bytes
 * flush against a PROT_NONE guard page reaches frame #1, then places a
 * truncated snapshot (4 bytes inside, 4 bytes past stack_size) against the
 * guard page and checks whether sample_memory_read() bounds the read or
 * faults inside the guard page.
 *
 * Requires elfutils libdw >= 0.194 (dwflst_sample_getframes) on x86-64 Linux.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <elf.h>
#include <elfutils/libdwfl.h>
#include <elfutils/libdwfl_stacktrace.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <libelf.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/ptrace.h>
#include <sys/user.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#if !defined(__x86_64__)
#error "tools/dwflst_sample.c currently supports x86-64 Linux only"
#endif

struct frame_ctx {
	Dwfl *dwfl;
	unsigned frameno;
	bool quiet;
	Dwarf_Addr pcs[64];
	Dwarf_Addr frame1_sp;
	bool has_frame1_sp;
};

static pid_t waitpid_eintr(pid_t pid, int *status, int options)
{
	pid_t r;

	do {
		r = waitpid(pid, status, options);
	} while (r < 0 && errno == EINTR);
	return r;
}

static void kill_and_reap(pid_t child)
{
	kill(child, SIGKILL);
	waitpid_eintr(child, NULL, 0);
}

static int64_t monotonic_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static bool is_our_sigstop(pid_t tid, int status)
{
	if (!WIFSTOPPED(status) || WSTOPSIG(status) != SIGSTOP)
		return false;
	siginfo_t si;
	if (ptrace(PTRACE_GETSIGINFO, tid, NULL, &si) != 0)
		return true;
	return si.si_signo == SIGSTOP && si.si_pid == getpid();
}

static int frame_cb(Dwfl_Frame *state, void *arg)
{
	struct frame_ctx *ctx = arg;
	Dwarf_Addr pc = 0;
	bool isactivation = false;

	if (!dwfl_frame_pc(state, &pc, &isactivation))
		return DWARF_CB_ABORT;

	Dwarf_Addr adj = pc - (isactivation ? 0 : 1);
	if (ctx->frameno < 64)
		ctx->pcs[ctx->frameno] = pc;
	if (ctx->frameno == 1) {
		Dwarf_Word sp = 0;
		/* DWARF register 7 on x86-64 is RSP (equal to frame 0's CFA). */
		if (dwfl_frame_reg(state, 7, &sp) == 0) {
			ctx->frame1_sp = sp;
			ctx->has_frame1_sp = true;
		}
	}
	if (!ctx->quiet) {
		Dwfl_Module *mod = dwfl_addrmodule(ctx->dwfl, adj);
		const char *sym = mod ? dwfl_module_addrname(mod, adj) : NULL;
		const char *src = dwfl_unwound_source_str(
			dwfl_frame_unwound_source(state));
		printf("#%-2u %#" PRIx64 " %-32s [%s]\n",
		       ctx->frameno, (uint64_t)adj,
		       sym ? sym : "[unknown]", src);
	}
	ctx->frameno++;
	return DWARF_CB_OK;
}

static void pack_x86_64_dwarf_regs(const struct user_regs_struct *u,
				   Dwarf_Word out[17], int mapping[17])
{
	out[0] = u->rax;
	out[1] = u->rdx;
	out[2] = u->rcx;
	out[3] = u->rbx;
	out[4] = u->rsi;
	out[5] = u->rdi;
	out[6] = u->rbp;
	out[7] = u->rsp;
	out[8] = u->r8;
	out[9] = u->r9;
	out[10] = u->r10;
	out[11] = u->r11;
	out[12] = u->r12;
	out[13] = u->r13;
	out[14] = u->r14;
	out[15] = u->r15;
	out[16] = u->rip;
	for (int i = 0; i < 17; i++)
		mapping[i] = i;
}

static ssize_t read_proc_mem(pid_t pid, uint64_t addr, void *buf, size_t len)
{
	char path[64];
	snprintf(path, sizeof(path), "/proc/%d/mem", (int)pid);
	int fd = open(path, O_RDONLY);
	if (fd < 0)
		return -1;

	size_t done = 0;
	while (done < len) {
		ssize_t n = pread(fd, (uint8_t *)buf + done, len - done,
				  (off_t)(addr + done));
		if (n <= 0)
			break;
		done += (size_t)n;
	}
	close(fd);
	return (ssize_t)done;
}

/* Launch child under PTRACE_TRACEME, stop deterministically at exec, then
 * optionally run for delay_ms while reinjecting workload signals before
 * stopping with our own SIGSTOP. */
static pid_t launch_and_stop(char **argv, int delay_ms)
{
	pid_t child = fork();
	if (child < 0) {
		perror("fork");
		return -1;
	}
	if (child == 0) {
		if (ptrace(PTRACE_TRACEME, 0, NULL, NULL) != 0) {
			perror("ptrace(PTRACE_TRACEME)");
			_exit(126);
		}
		raise(SIGSTOP);
		execvp(argv[0], argv);
		perror("execvp");
		_exit(127);
	}

	int status = 0;
	if (waitpid_eintr(child, &status, 0) < 0 || !WIFSTOPPED(status)) {
		fprintf(stderr, "child failed before initial ptrace stop\n");
		kill_and_reap(child);
		return -1;
	}
	if (ptrace(PTRACE_SETOPTIONS, child, NULL,
		   (void *)(unsigned long)(PTRACE_O_EXITKILL | PTRACE_O_TRACEEXEC)) != 0) {
		perror("ptrace(PTRACE_SETOPTIONS)");
		kill_and_reap(child);
		return -1;
	}

	int forward_sig = 0;
	for (;;) {
		if (ptrace(PTRACE_CONT, child, NULL, (void *)(long)forward_sig) != 0) {
			perror("ptrace(PTRACE_CONT)");
			kill_and_reap(child);
			return -1;
		}
		forward_sig = 0;
		if (waitpid_eintr(child, &status, 0) < 0 || !WIFSTOPPED(status)) {
			fprintf(stderr, "child exited before exec completed\n");
			kill_and_reap(child);
			return -1;
		}
		if ((status >> 8) == (SIGTRAP | (PTRACE_EVENT_EXEC << 8)))
			break;
		int sig = WSTOPSIG(status);
		if (sig != SIGTRAP && sig != SIGSTOP)
			forward_sig = sig;
	}

	if (delay_ms > 0) {
		if (ptrace(PTRACE_CONT, child, NULL, NULL) != 0) {
			perror("ptrace(PTRACE_CONT)");
			kill_and_reap(child);
			return -1;
		}

		int64_t deadline = monotonic_ms() + delay_ms;
		while (monotonic_ms() < deadline) {
			pid_t r = waitpid_eintr(child, &status, WNOHANG);
			if (r < 0) {
				perror("waitpid(WNOHANG)");
				kill_and_reap(child);
				return -1;
			}
			if (r == 0) {
				struct timespec ts = { .tv_sec = 0, .tv_nsec = 1000000 };
				nanosleep(&ts, NULL);
				continue;
			}
			if (!WIFSTOPPED(status)) {
				fprintf(stderr, "child terminated before delay elapsed (status=%#x)\n",
					status);
				return -1;
			}
			int sig = WSTOPSIG(status);
			if (ptrace(PTRACE_CONT, child, NULL, (void *)(long)sig) != 0) {
				perror("ptrace(PTRACE_CONT)");
				kill_and_reap(child);
				return -1;
			}
		}

		if (kill(child, SIGSTOP) != 0 && errno != ESRCH) {
			perror("kill(SIGSTOP)");
			kill_and_reap(child);
			return -1;
		}
		for (;;) {
			if (waitpid_eintr(child, &status, 0) < 0) {
				perror("waitpid");
				kill_and_reap(child);
				return -1;
			}
			if (!WIFSTOPPED(status)) {
				fprintf(stderr, "child terminated before sampling stop (status=%#x)\n",
					status);
				return -1;
			}
			if (is_our_sigstop(child, status))
				break;
			int sig = WSTOPSIG(status);
			if (ptrace(PTRACE_CONT, child, NULL, (void *)(long)sig) != 0) {
				perror("ptrace(PTRACE_CONT)");
				kill_and_reap(child);
				return -1;
			}
		}
	}
	return child;
}

static uintptr_t g_guard_lo;
static uintptr_t g_guard_hi;

static void guard_segv_handler(int sig, siginfo_t *si, void *uc)
{
	(void)sig;
	(void)uc;
	uintptr_t addr = (uintptr_t)si->si_addr;
	if (addr >= g_guard_lo && addr < g_guard_hi)
		_exit(100); /* Confirmed fault inside PROT_NONE guard page. */
	_exit(101);         /* Unrelated SIGSEGV outside guard page. */
}

static size_t count_proc_threads(pid_t pid)
{
	char task_dir[64];
	snprintf(task_dir, sizeof(task_dir), "/proc/%d/task", (int)pid);
	DIR *d = opendir(task_dir);
	if (!d)
		return 1;
	size_t n = 0;
	struct dirent *de;
	while ((de = readdir(d)) != NULL) {
		if (de->d_name[0] >= '0' && de->d_name[0] <= '9')
			n++;
	}
	closedir(d);
	return n;
}

static int run_guarded_worker(Dwfl *dwfl, Elf *elf, pid_t pid,
			      const uint8_t *guarded_stack, size_t snap_size,
			      uintptr_t guard_lo, uintptr_t guard_hi,
			      const Dwarf_Word *regs, uint32_t n_regs,
			      const int *regs_mapping, size_t n_regs_mapping,
			      bool expect_frame1, Dwarf_Addr expected_pc1)
{
	fflush(stdout);
	fflush(stderr);
	pid_t worker = fork();
	if (worker < 0) {
		perror("fork");
		return -1;
	}
	if (worker == 0) {
		g_guard_lo = guard_lo;
		g_guard_hi = guard_hi;
		struct sigaction sa;
		memset(&sa, 0, sizeof(sa));
		sa.sa_sigaction = guard_segv_handler;
		sa.sa_flags = SA_SIGINFO;
		sigaction(SIGSEGV, &sa, NULL);

		struct frame_ctx wctx = { .dwfl = dwfl, .frameno = 0, .quiet = true };
		int ret = dwflst_sample_getframes(dwfl, elf, pid, pid,
						  guarded_stack, snap_size,
						  regs, n_regs,
						  regs_mapping, n_regs_mapping,
						  frame_cb, &wctx);
		if (expect_frame1) {
			if (ret <= 0 && wctx.frameno >= 2 && wctx.pcs[1] == expected_pc1)
				_exit(0);
			_exit(3);
		}
		/* Reject frame_cb aborts (ret > 0) or fabricated frames (frameno != 1). */
		if (ret <= 0 && wctx.frameno == 1)
			_exit(0);
		_exit(2);
	}

	int status = 0;
	if (waitpid_eintr(worker, &status, 0) < 0) {
		perror("waitpid(boundary worker)");
		return -1;
	}
	if (!WIFEXITED(status))
		return 102;
	return WEXITSTATUS(status);
}

static int run_boundary_check(Dwfl *dwfl, Elf *elf, pid_t pid,
			      uint64_t rsp, const uint8_t *stack, size_t stack_len,
			      const Dwarf_Word *regs, uint32_t n_regs,
			      const int *regs_mapping, size_t n_regs_mapping,
			      const struct frame_ctx *full_ctx, bool strict)
{
	if (!full_ctx->has_frame1_sp || full_ctx->frame1_sp < rsp + 8) {
		fprintf(stderr, "boundary-check: cannot locate frame #0 return-address slot "
				"(rsp=%#" PRIx64 ", frame1_sp=%#" PRIx64 ")\n",
			rsp, (uint64_t)full_ctx->frame1_sp);
		return 1;
	}
	size_t hit = (size_t)(full_ctx->frame1_sp - 8 - rsp);
	if (hit + sizeof(uint64_t) > stack_len) {
		fprintf(stderr, "boundary-check: return-address slot offset %zu exceeds %zu-byte stack dump\n",
			hit, stack_len);
		return 1;
	}
	uint64_t slot_val = 0;
	memcpy(&slot_val, stack + hit, sizeof(slot_val));
	if (slot_val != full_ctx->pcs[1]) {
		fprintf(stderr, "boundary-check: stack[%zu]=%#" PRIx64 " does not match frame #1 PC %#" PRIx64 "\n",
			hit, slot_val, (uint64_t)full_ctx->pcs[1]);
		return 1;
	}

	long page_sz = sysconf(_SC_PAGESIZE);
	if (page_sz <= 0)
		page_sz = 4096;
	size_t full_size = hit + 8;
	size_t trunc_size = hit + 4;
	if (full_size > (size_t)page_sz) {
		fprintf(stderr, "boundary-check: slot end %zu exceeds page size %ld\n",
			full_size, page_sz);
		return 1;
	}

	uint8_t *pages = mmap(NULL, (size_t)page_sz * 2, PROT_READ | PROT_WRITE,
			      MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	if (pages == MAP_FAILED) {
		perror("mmap");
		return 1;
	}
	if (mprotect(pages + page_sz, (size_t)page_sz, PROT_NONE) != 0) {
		perror("mprotect");
		munmap(pages, (size_t)page_sz * 2);
		return 1;
	}

	uintptr_t guard_lo = (uintptr_t)(pages + page_sz);
	uintptr_t guard_hi = guard_lo + (size_t)page_sz;

	/* 1. Positive control: all 8 bytes of the return address flush against the guard page. */
	uint8_t *ctrl_stack = pages + page_sz - full_size;
	memcpy(ctrl_stack, stack, full_size);
	int ctrl_rc = run_guarded_worker(dwfl, elf, pid, ctrl_stack, full_size,
					 guard_lo, guard_hi, regs, n_regs,
					 regs_mapping, n_regs_mapping,
					 true, full_ctx->pcs[1]);
	if (ctrl_rc != 0) {
		fprintf(stderr, "boundary-check: ERROR (8-byte control failed to reach frame #1, worker rc=%d)\n",
			ctrl_rc);
		munmap(pages, (size_t)page_sz * 2);
		return 1;
	}

	/* 2. Truncated test: 4 bytes inside, 4 bytes past stack_size into PROT_NONE guard page. */
	uint8_t *trunc_stack = pages + page_sz - trunc_size;
	memcpy(trunc_stack, stack, trunc_size);
	int rc = run_guarded_worker(dwfl, elf, pid, trunc_stack, trunc_size,
				    guard_lo, guard_hi, regs, n_regs,
				    regs_mapping, n_regs_mapping,
				    false, full_ctx->pcs[1]);
	munmap(pages, (size_t)page_sz * 2);

	if (rc == 100) {
		printf("boundary-check: OOB-READ (SIGSEGV in guard page reading 8-byte word at offset %zu of %zu-byte stack)\n",
		       hit, trunc_size);
		return strict ? 1 : 0;
	}
	if (rc != 0) {
		fprintf(stderr, "boundary-check: ERROR (unexpected worker result %d; expected guard fault or clean stop)\n",
			rc);
		return 1;
	}
	printf("boundary-check: PASS (bounded read at offset %zu of %zu-byte stack before guard page)\n",
	       hit, trunc_size);
	return 0;
}

int main(int argc, char **argv)
{
	int delay_ms = 50;
	size_t stack_bytes = 8192;
	bool boundary_check = false;
	bool strict = false;
	int idx = 1;

	while (idx < argc) {
		if (strcmp(argv[idx], "--delay-ms") == 0 && idx + 1 < argc) {
			char *end = NULL;
			long v = strtol(argv[idx + 1], &end, 10);
			if (!end || *end != '\0' || v <= 0 || v > 60000) {
				fprintf(stderr, "--delay-ms must be an integer in 1..60000: %s\n",
					argv[idx + 1]);
				return 2;
			}
			delay_ms = (int)v;
			idx += 2;
		} else if (strcmp(argv[idx], "--stack-bytes") == 0 && idx + 1 < argc) {
			long v = strtol(argv[idx + 1], NULL, 0);
			if (v <= 0 || v > 65536) {
				fprintf(stderr, "invalid --stack-bytes: %s\n", argv[idx + 1]);
				return 2;
			}
			stack_bytes = (size_t)v;
			idx += 2;
		} else if (strcmp(argv[idx], "--boundary-check") == 0) {
			boundary_check = true;
			idx++;
		} else if (strcmp(argv[idx], "--strict") == 0) {
			strict = true;
			idx++;
		} else if (strcmp(argv[idx], "--") == 0) {
			idx++;
			break;
		} else if (argv[idx][0] == '-') {
			fprintf(stderr, "Unknown option: %s\n", argv[idx]);
			return 2;
		} else {
			break;
		}
	}

	if (idx >= argc) {
		fprintf(stderr,
			"Usage: %s [--delay-ms MS] [--stack-bytes N] [--boundary-check] [--strict] [--] PROGRAM [ARGS...]\n",
			argv[0]);
		return 2;
	}

	elf_version(EV_CURRENT);

	pid_t child = launch_and_stop(&argv[idx], delay_ms);
	if (child < 0)
		return 1;

	size_t n_threads = count_proc_threads(child);
	if (n_threads > 1) {
		fprintf(stderr, "warning: process has %zu threads; dwflst-sample captures the leader thread only\n",
			n_threads);
	}

	struct user_regs_struct uregs;
	if (ptrace(PTRACE_GETREGS, child, NULL, &uregs) != 0) {
		perror("ptrace(PTRACE_GETREGS)");
		kill_and_reap(child);
		return 1;
	}

	uint8_t *stack = malloc(stack_bytes);
	if (!stack) {
		perror("malloc");
		kill_and_reap(child);
		return 1;
	}
	ssize_t got = read_proc_mem(child, uregs.rsp, stack, stack_bytes);

	static char *debuginfo_path;
	static const Dwfl_Callbacks cb = {
		.find_elf = dwfl_linux_proc_find_elf,
		.find_debuginfo = dwfl_standard_find_debuginfo,
		.debuginfo_path = &debuginfo_path,
	};
	Dwfl *dwfl = dwfl_begin(&cb);
	int rc = 1;
	int exe_fd = -1;
	Elf *exe_elf = NULL;

	if (got <= 0 || !dwfl) {
		fprintf(stderr, "failed to read stack (%zd) or initialize Dwfl\n", got);
		goto cleanup;
	}
	if (dwfl_linux_proc_report(dwfl, child) != 0 ||
	    dwfl_report_end(dwfl, NULL, NULL) != 0) {
		fprintf(stderr, "dwfl_linux_proc_report: %s\n", dwfl_errmsg(-1));
		goto cleanup;
	}

	char exe_path[64];
	snprintf(exe_path, sizeof(exe_path), "/proc/%d/exe", (int)child);
	exe_fd = open(exe_path, O_RDONLY);
	if (exe_fd < 0 || !(exe_elf = elf_begin(exe_fd, ELF_C_READ, NULL))) {
		fprintf(stderr, "failed to open %s\n", exe_path);
		goto cleanup;
	}

	Dwarf_Word dwarf_regs[17];
	int regs_mapping[17];
	pack_x86_64_dwarf_regs(&uregs, dwarf_regs, regs_mapping);
	struct frame_ctx ctx = { .dwfl = dwfl, .frameno = 0, .quiet = false };
	int ret = dwflst_sample_getframes(dwfl, exe_elf, child, child,
					  stack, (size_t)got,
					  dwarf_regs, 17,
					  regs_mapping, 17,
					  frame_cb, &ctx);
	if (ret > 0 || ctx.frameno == 0) {
		fprintf(stderr, "dwflst_sample_getframes: %s (ret=%d, frames=%u)\n",
			dwfl_errmsg(-1), ret, ctx.frameno);
		goto cleanup;
	}
	rc = 0;

	if (boundary_check) {
		if (ctx.frameno < 2) {
			fprintf(stderr, "boundary-check: need at least 2 frames, got %u\n",
				ctx.frameno);
			rc = 1;
		} else {
			rc = run_boundary_check(dwfl, exe_elf, child,
						uregs.rsp, stack, (size_t)got,
						dwarf_regs, 17,
						regs_mapping, 17,
						&ctx, strict);
		}
	}

cleanup:
	if (dwfl)
		dwfl_end(dwfl);
	if (exe_elf)
		elf_end(exe_elf);
	if (exe_fd >= 0)
		close(exe_fd);
	free(stack);
	kill_and_reap(child);
	return rc;
}
