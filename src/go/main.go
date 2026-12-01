// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

// Go workload. Every scenario ends in spin():
//
//	recursion:  main.main > scenarioRecursion > recurse x16 > spin
//	closure:    main.main > scenarioClosure > apply > main.scenarioClosure.func1 > spin
//	interface:  main.main > scenarioInterface > (*impl).work > spin
//	sort:       main.main > scenarioSort > sort.Slice internals > comparator > spin
//	goroutine:  runtime.goexit > main.scenarioGoroutine.func1 > recurse x8 > spin
//	stackgrow:  runtime.goexit > main.scenarioStackGrow.func1 > stackGrow x32 (triggers runtime.morestack) > spin
//	defer:      main.main > scenarioPanic > panicker > runtime panic machinery > deferred func > spin
package main

import (
	"os"
	"sort"
	"strconv"
	"sync"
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

//go:noinline
func stackGrow(depth int, n uint64) uint64 {
	var buf [512]byte
	buf[0] = byte(depth)
	buf[len(buf)-1] = 1
	if depth == 0 {
		return spin(n) + uint64(buf[0]) + uint64(buf[len(buf)-1])
	}
	return stackGrow(depth-1, n) + uint64(buf[0]) + uint64(buf[len(buf)-1])
}

//go:noinline
func scenarioStackGrow(n uint64) {
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		sink = stackGrow(32, n)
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
	n := uint64(2000000)
	for r := 0; r < rounds; r++ {
		scenarioRecursion(n)
		scenarioClosure(n)
		scenarioInterface(n)
		scenarioSort(n)
		scenarioGoroutine(n)
		scenarioStackGrow(n)
		scenarioPanic(n)
	}
}
