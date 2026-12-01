// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

// Go with cgo: chains cross between the goroutine stack and the system
// stack, and between Go and C frames.
//
//	go2c:    main.main > scenarioGoToC > _Cfunc_c_spin > runtime.cgocall > runtime.asmcgocall
//	         (switches to the system stack) > c_spin (C)
//	c2go:    main.main > scenarioCToGo > _Cfunc_c_call_go > runtime.cgocall > runtime.asmcgocall
//	         > c_call_go (C) > crosscall2 > runtime.cgocallback (back on the goroutine stack)
//	         > ... > main.goCallback > spin
//	cthread: start_thread > c_thread_fn (C pthread) > crosscall2 > ... > main.goCallback > spin
package main

/*
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern unsigned long goCallback(unsigned long n);

static volatile unsigned long csink;

__attribute__((noinline)) static unsigned long c_spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	csink = s;
	return s;
}

__attribute__((noinline)) static unsigned long c_call_go(unsigned long n)
{
	return goCallback(n) + 1;
}

static void *c_thread_fn(void *arg)
{
	csink = goCallback((unsigned long)arg);
	return 0;
}

static void c_thread(unsigned long n)
{
	pthread_t t;
	int err = pthread_create(&t, 0, c_thread_fn, (void *)n);

	if (err) {
		fprintf(stderr, "pthread_create: %s\n", strerror(err));
		exit(1);
	}
	pthread_join(t, 0);
}
*/
import "C"

import (
	"os"
	"strconv"
)

var sink uint64

//go:noinline
func spin(n uint64) uint64 {
	var s uint64
	for i := uint64(0); i < n; i++ {
		s += i ^ (s >> 3)
	}
	sink = s
	return s
}

//export goCallback
func goCallback(n C.ulong) C.ulong { return C.ulong(spin(uint64(n))) }

//go:noinline
func scenarioGoToC(n uint64) { sink = uint64(C.c_spin(C.ulong(n))) }

//go:noinline
func scenarioCToGo(n uint64) { sink = uint64(C.c_call_go(C.ulong(n))) }

//go:noinline
func scenarioCThread(n uint64) { C.c_thread(C.ulong(n)) }

func main() {
	rounds := 40
	if len(os.Args) > 1 {
		rounds, _ = strconv.Atoi(os.Args[1])
	}
	n := uint64(2000000)
	for r := 0; r < rounds; r++ {
		scenarioGoToC(n)
		scenarioCToGo(n)
		scenarioCThread(n)
	}
}
