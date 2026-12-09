#!/bin/bash
set -eu
src=${REPO:?Set REPO to the perf-backtrace-test-progs checkout}/src/cfi
record=${RECORD_PERF:-${PERF:-perf}}
cd "${OUT:-$REPO/build/unwind-experiments}/debug-bridge"
gcc -O2 -g -fomit-frame-pointer -fno-unwind-tables -fno-asynchronous-unwind-tables -c "$src/driver.c" -o driver-debug.o
gcc -O2 -g -fomit-frame-pointer -fno-unwind-tables -fno-asynchronous-unwind-tables -c "$src/leaf.c" -o leaf-debug.o
gcc -o all-debug driver-debug.o leaf-debug.o debug.o
gcc -no-pie -o all-debug-exec driver-debug.o leaf-debug.o debug.o
gcc -no-pie -o mixed-exec driver.o leaf.o debug.o
for name in all-debug all-debug-exec mixed-exec; do
    "$record" record -N -q -e cpu-clock:u -F 499 --call-graph dwarf,8192 -o "$name.data" -- "./$name" 140
done
