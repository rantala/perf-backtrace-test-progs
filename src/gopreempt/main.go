// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

// Two goroutines share one P and spin in loops without calls, so the
// runtime can only switch between them by asynchronous preemption:
//
//	signal:  runtime.goexit > main.main.func1 > main.preemptWorker > main.preemptSpin
//	         > [SIGURG frame] > runtime.sigtramp > ... > runtime.doSigPreempt
//	resumed: runtime.goexit > main.main.func1 > main.preemptWorker > main.preemptSpin
//	         > runtime.asyncPreempt (injected call) > runtime.asyncPreempt2
//
// The signal handler makes the interrupted goroutine call asyncPreempt
// from whatever instruction it was executing, so the return address of
// that frame is not preceded by a call instruction.
package main

import (
	"os"
	"runtime"
	"strconv"
	"sync"
)

var sink [2]uint64

//go:noinline
func preemptSpin(n uint64) uint64 {
	var s uint64
	for i := uint64(0); i < n; i++ {
		s += i ^ (s >> 3)
	}
	return s
}

//go:noinline
func preemptWorker(slot int, n uint64) {
	sink[slot] += preemptSpin(n)
}

func main() {
	rounds := 40
	if len(os.Args) > 1 {
		var err error
		rounds, err = strconv.Atoi(os.Args[1])
		if err != nil || rounds < 1 || len(os.Args) > 3 ||
			(len(os.Args) == 3 && os.Args[2] != "go_preempt") {
			println("usage:", os.Args[0], "[rounds [go_preempt]]")
			os.Exit(2)
		}
	}
	runtime.GOMAXPROCS(1)
	for r := 0; r < rounds; r++ {
		var wg sync.WaitGroup
		for slot := range sink {
			slot := slot
			wg.Add(1)
			go func() {
				defer wg.Done()
				preemptWorker(slot, 25000000)
			}()
		}
		wg.Wait()
	}
}
