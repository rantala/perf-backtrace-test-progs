// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Print each frame unwound by libdwfl along with dwfl_frame_unwound_source()
 * ([initial], [eh_frame], [dwarf], [ebl]). Useful for verifying whether
 * libdw unwound a fixture via CFI or silently fell back to EBL frame pointers.
 *
 * Requires elfutils libdw >= 0.193 (dwfl_frame_unwound_source).
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <elfutils/libdwfl.h>
#include <errno.h>
#include <inttypes.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ptrace.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define MAX_TRACED_TIDS 1024

struct tid_set {
	pid_t tids[MAX_TRACED_TIDS];
	bool stopped[MAX_TRACED_TIDS];
	size_t count;
	bool overflow;
};

struct walk_ctx {
	Dwfl *dwfl;
	unsigned total_frames;
	bool had_error;
};

struct frame_ctx {
	Dwfl *dwfl;
	unsigned frameno;
};

static pid_t waitpid_eintr(pid_t pid, int *status, int options)
{
	pid_t r;

	do {
		r = waitpid(pid, status, options);
	} while (r < 0 && errno == EINTR);
	return r;
}

static int tgkill_tid(pid_t tgid, pid_t tid, int sig)
{
	return (int)syscall(SYS_tgkill, tgid, tid, sig);
}

static void kill_and_reap(pid_t leader, const struct tid_set *set)
{
	kill(leader, SIGKILL);
	if (set) {
		for (size_t i = 0; i < set->count; i++) {
			if (set->tids[i] != leader)
				waitpid_eintr(set->tids[i], NULL, __WALL);
		}
	}
	waitpid_eintr(leader, NULL, __WALL);
}

static int64_t monotonic_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static ssize_t tid_find(const struct tid_set *set, pid_t tid)
{
	for (size_t i = 0; i < set->count; i++) {
		if (set->tids[i] == tid)
			return (ssize_t)i;
	}
	return -1;
}

static bool tid_add(struct tid_set *set, pid_t tid, bool stopped)
{
	ssize_t idx = tid_find(set, tid);
	if (idx >= 0) {
		set->stopped[idx] = stopped;
		return true;
	}
	if (set->count >= MAX_TRACED_TIDS) {
		set->overflow = true;
		return false;
	}
	set->tids[set->count] = tid;
	set->stopped[set->count] = stopped;
	set->count++;
	return true;
}

static void tid_remove(struct tid_set *set, pid_t tid)
{
	ssize_t idx = tid_find(set, tid);
	if (idx < 0)
		return;
	set->count--;
	set->tids[idx] = set->tids[set->count];
	set->stopped[idx] = set->stopped[set->count];
}

static bool is_our_sigstop(pid_t tid, int status)
{
	if (!WIFSTOPPED(status) || WSTOPSIG(status) != SIGSTOP)
		return false;
	siginfo_t si;
	if (ptrace(PTRACE_GETSIGINFO, tid, NULL, &si) != 0)
		return false;
	return si.si_signo == SIGSTOP && si.si_pid == getpid();
}

static bool all_tids_stopped(const struct tid_set *set)
{
	for (size_t i = 0; i < set->count; i++) {
		if (!set->stopped[i])
			return false;
	}
	return set->count > 0;
}

/* Verify that every live thread in /proc/<leader>/task is in our stopped set. */
static bool verify_all_proc_tids_stopped(pid_t leader, const struct tid_set *set)
{
	char task_dir[64];
	snprintf(task_dir, sizeof(task_dir), "/proc/%d/task", (int)leader);
	DIR *d = opendir(task_dir);
	if (!d)
		return false;
	bool ok = true;
	struct dirent *de;
	while ((de = readdir(d)) != NULL) {
		char *end = NULL;
		long v = strtol(de->d_name, &end, 10);
		if (!end || *end != '\0' || v <= 0)
			continue;
		pid_t tid = (pid_t)v;
		ssize_t idx = tid_find(set, tid);
		if (idx < 0 || !set->stopped[idx]) {
			fprintf(stderr, "TID %d is not ptrace-stopped\n", (int)tid);
			ok = false;
		}
	}
	closedir(d);
	return ok;
}

static int frame_cb(Dwfl_Frame *state, void *arg)
{
	struct frame_ctx *ctx = arg;
	Dwarf_Addr pc;
	bool isactivation = false;

	if (!dwfl_frame_pc(state, &pc, &isactivation))
		return DWARF_CB_ABORT;

	Dwarf_Addr adj = pc - (isactivation ? 0 : 1);
	Dwfl_Module *mod = dwfl_addrmodule(ctx->dwfl, adj);
	const char *sym = mod ? dwfl_module_addrname(mod, adj) : NULL;
	const char *src = dwfl_unwound_source_str(dwfl_frame_unwound_source(state));

	printf("#%-2u %#" PRIx64 " %-32s [%s]\n",
	       ctx->frameno++, (uint64_t)adj, sym ? sym : "[unknown]", src);
	return DWARF_CB_OK;
}

static int thread_cb(Dwfl_Thread *thread, void *arg)
{
	struct walk_ctx *walk = arg;
	struct frame_ctx ctx = { .dwfl = walk->dwfl, .frameno = 0 };
	int tid = (int)dwfl_thread_tid(thread);

	printf("TID %d:\n", tid);
	int rc = dwfl_thread_getframes(thread, frame_cb, &ctx);
	walk->total_frames += ctx.frameno;
	if (rc > 0) {
		fprintf(stderr, "TID %d: frame callback aborted (rc=%d)\n", tid, rc);
		walk->had_error = true;
	} else if (ctx.frameno == 0 && rc < 0) {
		fprintf(stderr, "TID %d: dwfl_thread_getframes: %s\n",
			tid, dwfl_errmsg(-1));
		walk->had_error = true;
	}
	return DWARF_CB_OK;
}

static int inspect_pid(pid_t pid, bool assume_stopped)
{
	static char *debuginfo_path;
	static const Dwfl_Callbacks cb = {
		.find_elf = dwfl_linux_proc_find_elf,
		.find_debuginfo = dwfl_standard_find_debuginfo,
		.debuginfo_path = &debuginfo_path,
	};
	Dwfl *dwfl = dwfl_begin(&cb);

	if (!dwfl) {
		fprintf(stderr, "dwfl_begin: %s\n", dwfl_errmsg(-1));
		return 1;
	}
	if (dwfl_linux_proc_report(dwfl, pid) != 0 ||
	    dwfl_report_end(dwfl, NULL, NULL) != 0) {
		fprintf(stderr, "dwfl_linux_proc_report: %s\n", dwfl_errmsg(-1));
		dwfl_end(dwfl);
		return 1;
	}
	if (dwfl_linux_proc_attach(dwfl, pid, assume_stopped) != 0) {
		fprintf(stderr, "dwfl_linux_proc_attach: %s\n", dwfl_errmsg(-1));
		dwfl_end(dwfl);
		return 1;
	}

	struct walk_ctx walk = { .dwfl = dwfl, .total_frames = 0, .had_error = false };
	int rc = dwfl_getthreads(dwfl, thread_cb, &walk);
	if (rc < 0) {
		fprintf(stderr, "dwfl_getthreads: %s\n", dwfl_errmsg(-1));
		walk.had_error = true;
	}
	dwfl_end(dwfl);
	if (walk.had_error || walk.total_frames == 0) {
		if (!walk.had_error)
			fprintf(stderr, "no frames unwound for PID %d\n", (int)pid);
		return 1;
	}
	return 0;
}

/* Launch child under PTRACE_TRACEME with PTRACE_O_TRACECLONE so every thread
 * is auto-traced, run for delay_ms while forwarding workload signals, then
 * stop every live thread with per-thread tgkill(SIGSTOP). */
static pid_t launch_and_stop(char **argv, int delay_ms, struct tid_set *set)
{
	memset(set, 0, sizeof(*set));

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
	if (waitpid_eintr(child, &status, __WALL) < 0 || !WIFSTOPPED(status)) {
		fprintf(stderr, "child failed before initial ptrace stop\n");
		kill_and_reap(child, set);
		return -1;
	}
	unsigned long opts = PTRACE_O_EXITKILL | PTRACE_O_TRACEEXEC | PTRACE_O_TRACECLONE;
	if (ptrace(PTRACE_SETOPTIONS, child, NULL, (void *)opts) != 0) {
		perror("ptrace(PTRACE_SETOPTIONS)");
		kill_and_reap(child, set);
		return -1;
	}

	/* Run through execvp until the deterministic PTRACE_EVENT_EXEC stop. */
	int forward_sig = 0;
	for (;;) {
		if (ptrace(PTRACE_CONT, child, NULL, (void *)(long)forward_sig) != 0) {
			perror("ptrace(PTRACE_CONT)");
			kill_and_reap(child, set);
			return -1;
		}
		forward_sig = 0;
		if (waitpid_eintr(child, &status, __WALL) < 0 || !WIFSTOPPED(status)) {
			fprintf(stderr, "child exited before exec completed\n");
			kill_and_reap(child, set);
			return -1;
		}
		if ((status >> 8) == (SIGTRAP | (PTRACE_EVENT_EXEC << 8)))
			break;
		int sig = WSTOPSIG(status);
		if (sig != SIGTRAP && sig != SIGSTOP)
			forward_sig = sig;
	}

	tid_add(set, child, false);
	if (ptrace(PTRACE_CONT, child, NULL, NULL) != 0) {
		perror("ptrace(PTRACE_CONT)");
		kill_and_reap(child, set);
		return -1;
	}

	/* Service clone events and reinject workload signals during delay_ms. */
	int64_t deadline = monotonic_ms() + delay_ms;
	while (monotonic_ms() < deadline) {
		pid_t tid = waitpid_eintr(-1, &status, __WALL | WNOHANG);
		if (tid < 0) {
			perror("waitpid(WNOHANG)");
			kill_and_reap(child, set);
			return -1;
		}
		if (tid == 0) {
			struct timespec ts = { .tv_sec = 0, .tv_nsec = 1000000 };
			nanosleep(&ts, NULL);
			continue;
		}
		if (!WIFSTOPPED(status)) {
			tid_remove(set, tid);
			if (tid == child || set->count == 0) {
				fprintf(stderr, "child terminated before delay elapsed (status=%#x)\n",
					status);
				kill_and_reap(child, set);
				return -1;
			}
			continue;
		}
		int event = status >> 16;
		int sig = WSTOPSIG(status);
		if (event == PTRACE_EVENT_CLONE) {
			unsigned long new_tid = 0;
			if (ptrace(PTRACE_GETEVENTMSG, tid, NULL, &new_tid) == 0 && new_tid > 0)
				tid_add(set, (pid_t)new_tid, false);
			ptrace(PTRACE_CONT, tid, NULL, NULL);
			continue;
		}
		/* Newly cloned child receives an initial SIGSTOP; register and continue it. */
		if (tid_find(set, tid) < 0) {
			tid_add(set, tid, false);
			ptrace(PTRACE_CONT, tid, NULL, (sig == SIGSTOP) ? NULL : (void *)(long)sig);
			continue;
		}
		if (sig == SIGSTOP && !is_our_sigstop(tid, status)) {
			/* Initial SIGSTOP on an already-registered new clone. */
			ptrace(PTRACE_CONT, tid, NULL, NULL);
			continue;
		}
		ptrace(PTRACE_CONT, tid, NULL, (void *)(long)sig);
	}

	if (set->overflow) {
		fprintf(stderr, "too many threads (>%d)\n", MAX_TRACED_TIDS);
		kill_and_reap(child, set);
		return -1;
	}

	/* Send directed per-thread SIGSTOP to every live traced thread. */
	for (size_t i = 0; i < set->count; i++) {
		if (tgkill_tid(child, set->tids[i], SIGSTOP) != 0 && errno != ESRCH) {
			perror("tgkill(SIGSTOP)");
			kill_and_reap(child, set);
			return -1;
		}
	}

	/* Bounded wait until every traced thread reaches a ptrace stop. */
	int64_t stop_deadline = monotonic_ms() + 5000;
	while (!all_tids_stopped(set)) {
		if (monotonic_ms() >= stop_deadline) {
			fprintf(stderr, "timed out waiting for all threads to stop\n");
			kill_and_reap(child, set);
			return -1;
		}
		pid_t tid = waitpid_eintr(-1, &status, __WALL | WNOHANG);
		if (tid < 0) {
			perror("waitpid(stop)");
			kill_and_reap(child, set);
			return -1;
		}
		if (tid == 0) {
			struct timespec ts = { .tv_sec = 0, .tv_nsec = 1000000 };
			nanosleep(&ts, NULL);
			continue;
		}
		if (!WIFSTOPPED(status)) {
			tid_remove(set, tid);
			if (tid == child || set->count == 0) {
				fprintf(stderr, "child terminated before sampling stop (status=%#x)\n",
					status);
				kill_and_reap(child, set);
				return -1;
			}
			continue;
		}
		int event = status >> 16;
		int sig = WSTOPSIG(status);
		if (event == PTRACE_EVENT_CLONE) {
			unsigned long new_tid = 0;
			if (ptrace(PTRACE_GETEVENTMSG, tid, NULL, &new_tid) == 0 && new_tid > 0) {
				tid_add(set, (pid_t)new_tid, false);
				tgkill_tid(child, (pid_t)new_tid, SIGSTOP);
			}
			/* Keep this thread stopped after clone? No, let our SIGSTOP stop it cleanly. */
			ptrace(PTRACE_CONT, tid, NULL, NULL);
			tgkill_tid(child, tid, SIGSTOP);
			continue;
		}
		ssize_t idx = tid_find(set, tid);
		if (idx < 0) {
			if (!tid_add(set, tid, sig == SIGSTOP)) {
				fprintf(stderr, "too many threads (>%d)\n", MAX_TRACED_TIDS);
				kill_and_reap(child, set);
				return -1;
			}
			if (sig != SIGSTOP) {
				ptrace(PTRACE_CONT, tid, NULL, (void *)(long)sig);
				tgkill_tid(child, tid, SIGSTOP);
			}
			continue;
		}
		if (sig == SIGSTOP) {
			set->stopped[idx] = true;
			continue;
		}
		/* Reinject racing workload signal and re-wait for our SIGSTOP. */
		ptrace(PTRACE_CONT, tid, NULL, (void *)(long)sig);
	}

	if (!verify_all_proc_tids_stopped(child, set)) {
		kill_and_reap(child, set);
		return -1;
	}
	return child;
}

int main(int argc, char **argv)
{
	int delay_ms = 50;
	pid_t target_pid = 0;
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
		} else if (strcmp(argv[idx], "--pid") == 0 && idx + 1 < argc) {
			target_pid = (pid_t)strtol(argv[idx + 1], NULL, 10);
			idx += 2;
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

	if (target_pid > 0) {
		if (idx < argc) {
			fprintf(stderr, "--pid cannot be combined with a command\n");
			return 2;
		}
		return inspect_pid(target_pid, false);
	}
	if (idx >= argc) {
		fprintf(stderr,
			"Usage: %s [--delay-ms MS] [--] PROGRAM [ARGS...]\n"
			"       %s --pid PID\n",
			argv[0], argv[0]);
		return 2;
	}

	struct tid_set set;
	pid_t child = launch_and_stop(&argv[idx], delay_ms, &set);
	if (child < 0)
		return 1;

	int rc = inspect_pid(child, true);
	kill_and_reap(child, &set);
	return rc;
}
