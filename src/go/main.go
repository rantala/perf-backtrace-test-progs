// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

// Go workload. Every scenario ends in spin():
//
//	recursion:  main.main > scenarioRecursion > recurse x16 > spin
//	closure:    main.main > scenarioClosure > apply > main.scenarioClosure.func1 > spin
//	interface:  main.main > scenarioInterface > (*impl).work > spin
//	sort:       main.main > scenarioSort > sort.Slice internals > comparator > spin
//	goroutine:  runtime.goexit > main.scenarioGoroutine.func1 > recurse x8 > spin
//	stackgrow:  runtime.goexit > main.scenarioStackGrow.func1 > stackGrow x33 > spin (gc)
//	            ... > stackGrow > __morestack > stackGrow > spin (gccgo)
//	defer:      main.main > scenarioPanic > panicker > runtime panic machinery > deferred func > spin
package main

import (
	"os"
	"runtime"
	"sort"
	"strconv"
	"sync"
	"unsafe"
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

//go:noinline
func recurse(depth int, n uint64) uint64 {
	if depth == 0 {
		return spin(n)
	}
	return recurse(depth-1, n) + uint64(depth)
}

//go:noinline
func scenarioRecursion(n uint64) { sink = recurse(16, n) }

//go:noinline
func apply(f func(uint64) uint64, n uint64) uint64 { return f(n) + 1 }

//go:noinline
func scenarioClosure(n uint64) {
	k := sink & 7
	sink = apply(func(x uint64) uint64 { return spin(x) + k }, n)
}

type worker interface{ work(n uint64) uint64 }
type impl struct{}

//go:noinline
func (*impl) work(n uint64) uint64 { return spin(n) + 1 }

//go:noinline
func scenarioInterface(n uint64) {
	var w worker = &impl{}
	sink = w.work(n)
}

//go:noinline
func scenarioSort(n uint64) {
	v := make([]int, 24)
	for i := range v {
		v[i] = (i * 7919) % 24
	}
	sort.Slice(v, func(a, b int) bool {
		spin(n / 128)
		return v[a] < v[b]
	})
}

//go:noinline
func scenarioGoroutine(n uint64) {
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		sink = recurse(8, n)
		wg.Done()
	}()
	wg.Wait()
}

const stackFrameSize = 1024

// Keep the full array live on the stack under both compilers.
//
//go:noinline
func writeStackByte(buf *[stackFrameSize]byte, offset int) {
	buf[offset] = byte(offset)
}

//go:noinline
func stackGrow(depth int, n uint64, parent *[stackFrameSize]byte, seekSplit bool) (uint64, bool) {
	var buf [stackFrameSize]byte
	offset := depth & (len(buf) - 1)
	writeStackByte(&buf, offset)

	// Compare live addresses at the same point in time. Adjacent frames
	// descend by about one array, including space for saved registers.
	crossed := seekSplit && parent != nil &&
		uintptr(unsafe.Pointer(parent))-uintptr(unsafe.Pointer(&buf)) > 2*stackFrameSize
	if depth == 0 || crossed {
		return spin(n) + uint64(buf[offset]), crossed
	}
	result, crossed := stackGrow(depth-1, n, &buf, seekSplit)
	return result + uint64(buf[offset]), crossed
}

//go:noinline
func scenarioStackGrow(n uint64) {
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		depth, seekSplit := 32, runtime.Compiler == "gccgo"
		if seekSplit {
			// Allow for a multi-MiB initial segment. Sample at its
			// boundary so the split frame is close to the sampled SP.
			depth = 8192
		}
		result, crossed := stackGrow(depth, n, nil, seekSplit)
		if seekSplit && !crossed {
			panic("gccgo stack growth did not reach a split segment")
		}
		sink = result
		wg.Done()
	}()
	wg.Wait()
}

//go:noinline
func panicker(depth int, n uint64) {
	defer func() { spin(n / 4) }()
	if depth == 0 {
		panic("boom")
	}
	panicker(depth-1, n)
}

//go:noinline
func scenarioPanic(n uint64) {
	defer func() { recover() }()
	panicker(4, n)
}

func main() {
	rounds := 40
	if len(os.Args) > 1 {
		rounds, _ = strconv.Atoi(os.Args[1])
	}
	stackOnly := len(os.Args) == 3 && os.Args[2] == "go_stackgrow"
	if len(os.Args) > 2 && !stackOnly {
		os.Stderr.WriteString("Usage: " + os.Args[0] + " [rounds [go_stackgrow]]\n")
		os.Exit(2)
	}
	n := uint64(2000000)
	for r := 0; r < rounds; r++ {
		if stackOnly {
			scenarioStackGrow(n)
			continue
		}
		scenarioRecursion(n)
		scenarioClosure(n)
		scenarioInterface(n)
		scenarioSort(n)
		scenarioGoroutine(n)
		scenarioStackGrow(n)
		scenarioPanic(n)
	}
}
