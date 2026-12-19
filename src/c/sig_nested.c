// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Nested signal-in-signal (with SA_ONSTACK sigaltstack) and ucontext
 * (makecontext/swapcontext) stack-switch workloads:
 *   sig_nested:  main -> sig_nested_outer -> [SIGUSR1] -> sig_handler_a ->
 *                [SIGUSR2 on SA_ONSTACK] -> sig_handler_b -> sig_nested_spin
 *   swapcontext: main -> ctx_outer -> swapcontext -> __start_context ->
 *                ctx_entry -> ctx_spin
 *   siglongjmp:  main -> run_siglongjmp -> jmp_trigger -> [SIGUSR1 on
 *                SA_ONSTACK] -> jmp_handler -> siglongjmp, after which
 *                run_siglongjmp (which holds the sigsetjmp) calls jmp_spin
 *                on the main stack: main -> run_siglongjmp -> jmp_spin
 *   siglongjmp_same: same functions, but jmp_trigger calls jmp_throw,
 *                which siglongjmps on the same stack instead of raising
 *                the signal. The leaf chain is again
 *                main -> run_siglongjmp -> jmp_spin.
 *
 * Samples in jmp_spin must not show jmp_handler, jmp_throw or jmp_trigger:
 * those frames were abandoned by the jump, on the altstack or above
 * run_siglongjmp. An unwinder that keeps walking the abandoned signal frame, or
 * stops at the sigsetjmp landing pad, fails the expected chain.
 *
 * sig_handler_a installs a 16 KiB sigaltstack on its own stack frame and
 * raises SIGUSR2 via an inline kill() syscall (no callee frame below alt_buf),
 * so perf's default 65,528-byte stack dump captures sig_handler_b on alt_buf,
 * both rt_sigreturn frames, sig_handler_a, sig_nested_outer, and main.
 */
#define _GNU_SOURCE
#include <setjmp.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <ucontext.h>
#include <unistd.h>

static volatile unsigned long sink;
static unsigned long spin_iters = 2000000UL;
static pid_t self_pid;
static volatile sig_atomic_t handled_a;
static volatile sig_atomic_t handled_b;
static volatile sig_atomic_t on_altstack;
static volatile sig_atomic_t alt_restore_err;
static volatile uintptr_t alt_lo;
static volatile uintptr_t alt_hi;
static ucontext_t main_ctx, worker_ctx;
static sigjmp_buf jmp_env;
static unsigned char jmp_alt_buf[16384] __attribute__((aligned(16)));
static volatile sig_atomic_t jmp_handled;
static volatile sig_atomic_t jmp_on_altstack;
static volatile sig_atomic_t jmp_thrown;
static volatile sig_atomic_t jmp_fell_through;

__attribute__((noinline, noipa)) unsigned long sig_nested_spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

__attribute__((noinline, noipa)) static void sig_handler_b(int sig)
{
	volatile int local_marker = sig;
	uintptr_t sp = (uintptr_t)&local_marker;

	handled_b++;
	if (sp >= alt_lo && sp < alt_hi)
		on_altstack++;
	sink ^= sig_nested_spin(spin_iters);
}

__attribute__((noinline, noipa)) static void sig_handler_a(int sig)
{
	(void)sig;
	unsigned char alt_buf[16384] __attribute__((aligned(16)));
	stack_t ss = {
		.ss_sp = alt_buf,
		.ss_size = sizeof(alt_buf),
		.ss_flags = 0,
	};
	stack_t old_ss;

	handled_a++;
	alt_lo = (uintptr_t)alt_buf;
	alt_hi = alt_lo + sizeof(alt_buf);
	if (sigaltstack(&ss, &old_ss) != 0)
		_exit(1);
#if defined(__x86_64__)
	long ret;
	__asm__ volatile(
		"syscall"
		: "=a"(ret)
		: "0"(SYS_kill), "D"(self_pid), "S"(SIGUSR2)
		: "rcx", "r11", "memory");
	(void)ret;
#else
	raise(SIGUSR2);
#endif
	if (sigaltstack(&old_ss, NULL) != 0)
		alt_restore_err = 1;
}

__attribute__((noinline, noipa)) void sig_nested_outer(int rounds)
{
	for (int r = 0; r < rounds; r++)
		raise(SIGUSR1);
}

__attribute__((noinline, noipa)) unsigned long ctx_spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += (i * 5) ^ (s >> 2);
	sink = s;
	return s;
}

__attribute__((noinline, noipa)) void ctx_entry(void)
{
	sink ^= ctx_spin(spin_iters);
}

__attribute__((noinline, noipa)) void ctx_outer(int rounds, void *stack, size_t stack_sz)
{
	for (int r = 0; r < rounds; r++) {
		if (getcontext(&worker_ctx) != 0) {
			perror("getcontext");
			exit(1);
		}
		worker_ctx.uc_stack.ss_sp = stack;
		worker_ctx.uc_stack.ss_size = stack_sz;
		worker_ctx.uc_link = &main_ctx;
		makecontext(&worker_ctx, ctx_entry, 0);
		if (swapcontext(&main_ctx, &worker_ctx) != 0) {
			perror("swapcontext");
			exit(1);
		}
	}
}

__attribute__((noinline, noipa)) unsigned long jmp_spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += (i * 7) ^ (s >> 4);
	sink = s;
	return s;
}

__attribute__((noinline, noipa)) static void jmp_handler(int sig)
{
	volatile int local_marker = sig;
	uintptr_t sp = (uintptr_t)&local_marker;

	jmp_handled++;
	if (sp >= (uintptr_t)jmp_alt_buf &&
	    sp < (uintptr_t)jmp_alt_buf + sizeof(jmp_alt_buf))
		jmp_on_altstack++;
	siglongjmp(jmp_env, 1);
	_exit(3);
}

__attribute__((noinline, noipa)) static void jmp_throw(void)
{
	jmp_thrown++;
	siglongjmp(jmp_env, 1);
	_exit(3);
}

__attribute__((noinline, noipa)) static void jmp_trigger(int use_signal)
{
	if (use_signal)
		raise(SIGUSR1);
	else
		jmp_throw();
	/* Reached only when the jump did not happen. */
	jmp_fell_through = 1;
}

__attribute__((noinline, noipa)) int run_siglongjmp(int rounds, int use_signal)
{
	volatile int done = 0;
	volatile int rc = 0;
	stack_t ss = {
		.ss_sp = jmp_alt_buf,
		.ss_size = sizeof(jmp_alt_buf),
		.ss_flags = 0,
	};
	stack_t old_ss;
	struct sigaction sa, old_sa;
	sigset_t old_mask;

	if (use_signal) {
		sigset_t unblock;

		/* Each siglongjmp restores the mask saved by sigsetjmp. */
		sigemptyset(&unblock);
		sigaddset(&unblock, SIGUSR1);
		if (sigprocmask(SIG_UNBLOCK, &unblock, &old_mask) != 0) {
			perror("sigprocmask");
			return 1;
		}
		memset(&sa, 0, sizeof(sa));
		sa.sa_handler = jmp_handler;
		sigemptyset(&sa.sa_mask);
		sa.sa_flags = SA_ONSTACK;
		if (sigaction(SIGUSR1, &sa, &old_sa) != 0 ||
		    sigaltstack(&ss, &old_ss) != 0) {
			perror("siglongjmp setup");
			return 1;
		}
	}
	jmp_handled = 0;
	jmp_on_altstack = 0;
	jmp_thrown = 0;
	jmp_fell_through = 0;
	while (done < rounds) {
		if (sigsetjmp(jmp_env, 1) == 0) {
			jmp_trigger(use_signal);
			break;
		}
		sink ^= jmp_spin(spin_iters);
		done++;
	}
	if (done != rounds || jmp_fell_through ||
	    (use_signal &&
	     (jmp_handled != rounds || jmp_on_altstack != rounds || jmp_thrown != 0)) ||
	    (!use_signal && (jmp_thrown != rounds || jmp_handled != 0))) {
		fprintf(stderr,
			"siglongjmp%s: expected %d jumps, got done=%d handled=%d alt=%d thrown=%d fell_through=%d\n",
			use_signal ? "" : "_same", rounds, (int)done,
			(int)jmp_handled, (int)jmp_on_altstack, (int)jmp_thrown,
			(int)jmp_fell_through);
		rc = 1;
	}
	if (use_signal &&
	    (sigaltstack(&old_ss, NULL) != 0 ||
	     sigaction(SIGUSR1, &old_sa, NULL) != 0 ||
	     sigprocmask(SIG_SETMASK, &old_mask, NULL) != 0)) {
		perror("siglongjmp teardown");
		rc = 1;
	}
	return rc;
}

__attribute__((noinline, noipa)) int run_sig_nested(int rounds)
{
	sigset_t unblock;
	sigemptyset(&unblock);
	sigaddset(&unblock, SIGUSR1);
	sigaddset(&unblock, SIGUSR2);
	if (sigprocmask(SIG_UNBLOCK, &unblock, NULL) != 0) {
		perror("sigprocmask");
		return 1;
	}

	struct sigaction sa_a, sa_b;

	memset(&sa_a, 0, sizeof(sa_a));
	sa_a.sa_handler = sig_handler_a;
	sigemptyset(&sa_a.sa_mask);
	sa_a.sa_flags = 0;

	memset(&sa_b, 0, sizeof(sa_b));
	sa_b.sa_handler = sig_handler_b;
	sigemptyset(&sa_b.sa_mask);
	sa_b.sa_flags = SA_ONSTACK;

	if (sigaction(SIGUSR1, &sa_a, NULL) != 0 ||
	    sigaction(SIGUSR2, &sa_b, NULL) != 0) {
		perror("sigaction");
		return 1;
	}

	handled_a = 0;
	handled_b = 0;
	on_altstack = 0;
	alt_restore_err = 0;
	sig_nested_outer(rounds);
	if (handled_a != rounds || handled_b != rounds ||
	    on_altstack != rounds || alt_restore_err != 0) {
		fprintf(stderr,
			"sig_nested: expected %d deliveries on altstack, got a=%d b=%d alt=%d restore_err=%d\n",
			rounds, (int)handled_a, (int)handled_b, (int)on_altstack, (int)alt_restore_err);
		return 1;
	}
	return 0;
}

__attribute__((noinline, noipa)) int run_swapcontext(int rounds)
{
	unsigned char ctx_stack[16384] __attribute__((aligned(16)));

	memset(ctx_stack, 0, sizeof(ctx_stack));
	ctx_outer(rounds, ctx_stack, sizeof(ctx_stack));
	return 0;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 25;
	const char *mode = argc > 2 ? argv[2] : "all";

	self_pid = getpid();
	if (argc > 3) {
		fprintf(stderr,
			"Usage: %s [rounds [sig_nested|swapcontext|siglongjmp|siglongjmp_same]]\n",
			argv[0]);
		return 2;
	}
	if (strcmp(mode, "all") == 0) {
		if (run_sig_nested(rounds) != 0 || run_swapcontext(rounds) != 0 ||
		    run_siglongjmp(rounds, 1) != 0 || run_siglongjmp(rounds, 0) != 0)
			return 1;
	} else if (strcmp(mode, "siglongjmp") == 0) {
		if (run_siglongjmp(rounds, 1) != 0)
			return 1;
	} else if (strcmp(mode, "siglongjmp_same") == 0) {
		if (run_siglongjmp(rounds, 0) != 0)
			return 1;
	} else if (strcmp(mode, "sig_nested") == 0) {
		if (run_sig_nested(rounds) != 0)
			return 1;
	} else if (strcmp(mode, "swapcontext") == 0) {
		if (run_swapcontext(rounds) != 0)
			return 1;
	} else {
		fprintf(stderr, "Unknown scenario: %s\n", mode);
		return 2;
	}
	return (int)(sink & 0);
}
