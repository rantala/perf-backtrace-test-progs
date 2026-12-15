// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Samples taken inside libgcc's own unwinder, with its frames in
 * libgcc_s.so.1 live on the stack:
 *   unwind_backtrace: main > bt_outer > _Unwind_Backtrace > bt_callback > spin
 *   unwind_search:    main > raise_outer > personality_frame > raise_inner >
 *                     _Unwind_RaiseException > search_personality > spin
 *
 * _Unwind_Backtrace calls the trace callback for the first frame, which spins
 * and stops the walk (libgcc then returns _URC_FATAL_PHASE1_ERROR). For unwind_search, personality_frame
 * (src/unwinder/personality.S) names search_personality in its CIE. The
 * phase 1 search calls it with _UA_SEARCH_PHASE while _Unwind_RaiseException
 * is still running. It spins and continues the search, which finds no
 * handler, so _Unwind_RaiseException returns _URC_END_OF_STACK to raise_inner.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unwind.h>

#define NOINLINE __attribute__((noinline, noipa))

static volatile unsigned long sink;
static unsigned long iters = 2000000;
static int callbacks, searches;

NOINLINE unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

NOINLINE static _Unwind_Reason_Code bt_callback(struct _Unwind_Context *ctx, void *arg)
{
	(void)ctx;
	(void)arg;
	callbacks++;
	spin(iters);
	return _URC_NORMAL_STOP;
}

NOINLINE static int bt_outer(void)
{
	int before = callbacks;

	_Unwind_Backtrace(bt_callback, NULL);
	return callbacks == before + 1;
}

_Unwind_Reason_Code search_personality(int version, _Unwind_Action actions,
				       _Unwind_Exception_Class cls,
				       struct _Unwind_Exception *exc,
				       struct _Unwind_Context *ctx)
{
	(void)cls;
	(void)exc;
	(void)ctx;
	if (version == 1 && (actions & _UA_SEARCH_PHASE)) {
		searches++;
		spin(iters);
	}
	return _URC_CONTINUE_UNWIND;
}

static void exception_cleanup(_Unwind_Reason_Code reason, struct _Unwind_Exception *exc)
{
	(void)reason;
	(void)exc;
}

NOINLINE int raise_inner(void)
{
	struct _Unwind_Exception exc;

	memset(&exc, 0, sizeof(exc));
	memcpy(&exc.exception_class, "PBTPSRCH", sizeof(exc.exception_class));
	exc.exception_cleanup = exception_cleanup;
	return _Unwind_RaiseException(&exc) == _URC_END_OF_STACK;
}

extern int personality_frame(void);

NOINLINE static int raise_outer(void)
{
	int found = personality_frame();

	sink += found;	/* keep the call out of tail position */
	return found;
}

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;
	int backtrace = 1, search = 1;

	if (argc > 3) {
		fprintf(stderr, "Usage: %s [rounds [unwind_backtrace|unwind_search]]\n", argv[0]);
		return 2;
	}
	if (argc == 3) {
		backtrace = strcmp(argv[2], "unwind_backtrace") == 0;
		search = strcmp(argv[2], "unwind_search") == 0;
		if (!backtrace && !search) {
			fprintf(stderr, "Unknown scenario: %s\n", argv[2]);
			return 2;
		}
	}
	for (int r = 0; r < rounds; r++) {
		if (backtrace && !bt_outer()) {
			fprintf(stderr, "_Unwind_Backtrace did not stop after one callback\n");
			return 1;
		}
		if (search && !raise_outer()) {
			fprintf(stderr, "_Unwind_RaiseException did not return _URC_END_OF_STACK\n");
			return 1;
		}
	}
	if (callbacks != (backtrace ? rounds : 0) || searches != (search ? rounds : 0)) {
		fprintf(stderr, "expected %d callbacks and searches, got %d and %d\n",
			rounds, callbacks, searches);
		return 1;
	}
	return 0;
}
