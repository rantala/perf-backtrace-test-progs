// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * C corner cases for DWARF unwinding. Every scenario ends in spin() (or in
 * the vdso), with these chains, innermost last:
 *
 *   tailcall:   main > scenario_tailcall > [tail_a, gone after a tail call at -O2+] > tail_b > spin
 *   coldsplit:  main > scenario_coldsplit > hotcold.cold (gcc -O2+: separate FDE) > spin
 *   realign:    main > scenario_realign > realign (stack realigned, gcc DRAP CFA expression) > spin
 *   bigframe:   main > scenario_bigframe > bigframe (96 KiB frame, larger than the stack dump) > spin
 *   deep:       main > scenario_deep > deep x3000 (exceeds perf's default max-stack) > spin
 *   altstack:   main > scenario_altstack > raise > [signal frame] > altstack_handler (on sigaltstack) > spin
 *   ucontext:   __start_context > coro_fn > coro_inner > spin (own stack, makecontext/swapcontext)
 *   dlopen:     main > scenario_dlopen > plugin_run (libplugin-a.so or libplugin-b.so, alternately
 *               loaded at the same address, different CFI) > [plugin_b_inner] > dl_cb > spin
 *   noreturn:   main > scenario_noreturn > noret_caller (call is its last instruction) > noret_spin > spin
 *   vdso:       main > scenario_vdso > clock_gettime (libc) > __vdso_clock_gettime ([vdso])
 *   fork:       main > scenario_fork > fork_child > spin (in a forked child)
 *   fork_exec:  main > exec_child_spin > spin (after fork + execv)
 *   boundary:   main > scenario_boundary_frame > boundary_frame (65000 B frame near 65528 B dump edge) > spin
 *   nested_sig: main > scenario_nested_signal > raise > [sigframe] > nested_sig_handler > raise > [sigframe] > altstack_handler > spin
 *   inline:     main > scenario_inline > (inlined inl_a > inl_b) > spin
 *   smallstack: start_thread > smallstack_fn > recurse x4 > spin (PTHREAD_STACK_MIN stack)
 */
#define _GNU_SOURCE
#include <alloca.h>
#include <dlfcn.h>
#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <setjmp.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/auxv.h>
#include <sys/wait.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>
#include "work.h"

#define NOINLINE __attribute__((noinline))

static volatile unsigned long sink;
static volatile int rare_flag = 1;
static unsigned long iters = 2000000;

NOINLINE unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

NOINLINE unsigned long recurse(int depth, unsigned long n)
{
	unsigned long result;

	if (depth == 0)
		return spin(n);

	/* Keep the compiler from turning recursion into an accumulation loop. */
	result = recurse(depth - 1, n);
	__asm__ volatile("" : "+r" (result));
	return result + (unsigned long)depth;
}

/* tailcall */

NOINLINE unsigned long tail_b(unsigned long n)
{
	return spin(n) ^ 5;
}

NOINLINE unsigned long tail_a(unsigned long n)
{
	return tail_b(n + 1);		/* sibling call at -O2 */
}

NOINLINE void scenario_tailcall(void)
{
	sink = tail_a(iters);
}

/* coldsplit */

__attribute__((cold, noinline)) void rare_log(void)
{
	sink++;
}

NOINLINE unsigned long hotcold(unsigned long n, int rare)
{
	if (__builtin_expect(rare, 0)) {
		unsigned long r;

		rare_log();
		r = spin(n);
		rare_log();
		return r;
	}
	return n;
}

NOINLINE void scenario_coldsplit(void)
{
	sink = hotcold(iters, rare_flag);
}

/* realign */

NOINLINE unsigned long realign(unsigned long n, size_t m)
{
	char buf[128] __attribute__((aligned(64)));
	char *p = alloca(m);

	memset(buf, 3, sizeof(buf));
	memset(p, 4, m);
	return spin(n) + (unsigned long)buf[(n & 63)] + (unsigned long)p[m - 1];
}

NOINLINE void scenario_realign(void)
{
	sink = realign(iters, 100 + (sink & 127));
}

/* bigframe */

NOINLINE unsigned long bigframe(unsigned long n)
{
	volatile char buf[96 * 1024];
	unsigned long result;

	buf[0] = 1;
	buf[sizeof(buf) - 1] = 2;
	result = spin(n);

	/* Keep the whole array on the stack, including the unused middle. */
	__asm__ volatile("" : : "m" (buf));
	return result + buf[0] + buf[sizeof(buf) - 1];
}

NOINLINE void scenario_bigframe(void)
{
	sink = bigframe(iters);
}

/* boundary_frame: close to the 65528-byte default perf stack dump boundary */

NOINLINE unsigned long boundary_frame(unsigned long n)
{
	volatile char buf[65000];
	unsigned long result;

	buf[0] = 1;
	buf[sizeof(buf) - 1] = 2;
	result = spin(n);

	__asm__ volatile("" : : "m" (buf));
	return result + buf[0] + buf[sizeof(buf) - 1];
}

NOINLINE void scenario_boundary_frame(void)
{
	sink = boundary_frame(iters);
}

/* deep */

NOINLINE unsigned long deep(int depth, unsigned long n)
{
	unsigned long result;

	if (depth == 0)
		return spin(n);

	result = deep(depth - 1, n);
	__asm__ volatile("" : "+r" (result));
	return result + (unsigned long)depth;
}

NOINLINE void scenario_deep(void)
{
	sink = deep(3000, iters);
}

/* altstack */

static char altstack_mem[64 * 1024];

static NOINLINE void altstack_handler(int sig)
{
	sink = spin(iters) + (unsigned long)sig;
}

NOINLINE void scenario_altstack(void)
{
	raise(SIGUSR2);
	sink++;
}

/* nested_signal: SIGUSR1 on main stack raises SIGUSR2 on sigaltstack */

static NOINLINE void nested_sig_handler(int sig)
{
	raise(SIGUSR2);
	sink += (unsigned long)sig;
}

NOINLINE void scenario_nested_signal(void)
{
	raise(SIGUSR1);
	sink++;
}

/* ucontext */

static ucontext_t main_ctx, coro_ctx;
static char coro_stack[64 * 1024];

NOINLINE unsigned long coro_inner(unsigned long n)
{
	return spin(n) + 7;
}

static NOINLINE void coro_fn(void)
{
	sink = coro_inner(iters);
}

NOINLINE void scenario_ucontext(void)
{
	getcontext(&coro_ctx);
	coro_ctx.uc_stack.ss_sp = coro_stack;
	coro_ctx.uc_stack.ss_size = sizeof(coro_stack);
	coro_ctx.uc_link = &main_ctx;
	makecontext(&coro_ctx, coro_fn, 0);
	swapcontext(&main_ctx, &coro_ctx);
}

/* dlopen */

static NOINLINE unsigned long dl_cb(unsigned long n)
{
	return spin(n);
}

NOINLINE void scenario_dlopen(int round)
{
	const char *name = round & 1 ? "libplugin-b.so" : "libplugin-a.so";
	unsigned long (*run)(work_cb_t cb, unsigned long n);
	void *h = dlopen(name, RTLD_NOW | RTLD_LOCAL);

	if (!h) {
		fprintf(stderr, "dlopen: %s\n", dlerror());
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

/* noreturn */

static jmp_buf noret_jb;

NOINLINE __attribute__((noreturn)) void noret_spin(unsigned long n)
{
	sink = spin(n);
	longjmp(noret_jb, 1);
}

NOINLINE void noret_caller(unsigned long n)
{
	noret_spin(n);
}

NOINLINE void scenario_noreturn(void)
{
	if (!setjmp(noret_jb))
		noret_caller(iters);
}

/* vdso */

NOINLINE void scenario_vdso(void)
{
	struct timespec ts;

	for (unsigned long i = 0; i < iters / 16; i++) {
		clock_gettime(CLOCK_MONOTONIC, &ts);
		sink += (unsigned long)ts.tv_nsec;
	}
}

/* fork */

NOINLINE unsigned long fork_child(unsigned long n)
{
	return spin(n) + 1;
}

static void wait_for_child(pid_t pid)
{
	int status;

	if (pid < 0) {
		perror("fork");
		exit(1);
	}
	while (waitpid(pid, &status, 0) < 0) {
		if (errno == EINTR)
			continue;
		perror("waitpid");
		exit(1);
	}
	if (!WIFEXITED(status) || WEXITSTATUS(status)) {
		fprintf(stderr, "child %ld failed (wait status %#x)\n", (long)pid, status);
		exit(1);
	}
}

NOINLINE void scenario_fork(void)
{
	pid_t pid = fork();

	if (pid == 0) {
		sink = fork_child(iters);
		_exit(0);
	}
	wait_for_child(pid);
}

/* fork_exec */

NOINLINE unsigned long exec_child_spin(unsigned long n)
{
	return spin(n) + 2;
}

NOINLINE void scenario_fork_exec(void)
{
	pid_t pid = fork();

	if (pid == 0) {
		char *argv[] = { "/proc/self/exe", "--exec-child", NULL };
		/* Started as ld.so <program>: run the loader again with the program. */
		char *loader_argv[] = { "/proc/self/exe", (char *)getauxval(AT_EXECFN),
					"--exec-child", NULL };

		execv("/proc/self/exe", getauxval(AT_BASE) ? argv : loader_argv);
		perror("execv");
		_exit(127);
	}
	wait_for_child(pid);
}

/* inline */

static inline __attribute__((always_inline)) unsigned long inl_b(unsigned long n)
{
	return spin(n) + 1;
}

static inline __attribute__((always_inline)) unsigned long inl_a(unsigned long n)
{
	return inl_b(n) * 3;
}

NOINLINE void scenario_inline(void)
{
	sink = inl_a(iters);
}

/* smallstack */

static NOINLINE void *smallstack_fn(void *arg)
{
	(void)arg;
	sink = recurse(4, iters);
	return NULL;
}

NOINLINE void scenario_smallstack(void)
{
	pthread_attr_t a;
	pthread_t t;
	int err;

	pthread_attr_init(&a);
	pthread_attr_setstacksize(&a, PTHREAD_STACK_MIN);
	err = pthread_create(&t, &a, smallstack_fn, NULL);
	if (err) {
		fprintf(stderr, "pthread_create: %s\n", strerror(err));
		exit(1);
	}
	pthread_join(t, NULL);
	pthread_attr_destroy(&a);
}

int main(int argc, char **argv)
{
	int rounds;
	stack_t ss = { .ss_sp = altstack_mem, .ss_size = sizeof(altstack_mem) };
	struct sigaction sa_alt = { .sa_handler = altstack_handler, .sa_flags = SA_ONSTACK };
	struct sigaction sa_nested = { .sa_handler = nested_sig_handler };

	if (argc > 1 && strcmp(argv[1], "--exec-child") == 0) {
		sink = exec_child_spin(iters);
		return 0;
	}
	rounds = argc > 1 ? atoi(argv[1]) : 40;

	sigaltstack(&ss, NULL);
	sigaction(SIGUSR2, &sa_alt, NULL);
	sigaction(SIGUSR1, &sa_nested, NULL);
	for (int r = 0; r < rounds; r++) {
		scenario_tailcall();
		scenario_coldsplit();
		scenario_realign();
		scenario_bigframe();
		scenario_boundary_frame();
		scenario_deep();
		scenario_altstack();
		scenario_nested_signal();
		scenario_ucontext();
		scenario_dlopen(r);
		scenario_noreturn();
		scenario_vdso();
		scenario_fork();
		scenario_fork_exec();
		scenario_inline();
		scenario_smallstack();
	}
	return 0;
}
