#!/bin/bash
set -eu
src=${REPO:?Set REPO to the perf-backtrace-test-progs checkout}/src/cfi
out=${OUT:-$REPO/build/unwind-experiments}/debug-bridge
record=${RECORD_PERF:-${PERF:-perf}}
mkdir -p "$out"
cd "$out"
gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -c "$src/driver.c" -o driver.o
gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -c "$src/leaf.c" -o leaf.o
gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -c "$src/bridge.c" -o eh.o
gcc -O2 -g -fomit-frame-pointer -fno-unwind-tables -fno-asynchronous-unwind-tables -c "$src/bridge.c" -o debug.o
gcc -o debug-bridge-eh driver.o leaf.o eh.o
gcc -o debug-bridge-both driver.o leaf.o debug.o
objcopy --remove-section .debug_frame debug-bridge-both debug-bridge-hole
objcopy --only-keep-debug debug-bridge-both debug-bridge-side.debug
objcopy --strip-debug --add-gnu-debuglink=debug-bridge-side.debug debug-bridge-both debug-bridge-side
for prog in debug-bridge-eh debug-bridge-both debug-bridge-hole debug-bridge-side; do
    "$record" record -N -q -e cpu-clock:u -F 499 --call-graph dwarf,8192 -o "$prog.data" -- "./$prog" 140
done
