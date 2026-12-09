#!/bin/bash
set -eu
src=${REPO:?Set REPO to the perf-backtrace-test-progs checkout}/src/cfi
here=$(cd "$(dirname "$0")" && pwd)
out=${OUT:-$REPO/build/unwind-experiments}/register-rules
record=${RECORD_PERF:-${PERF:-perf}}
mkdir -p "$out"
cd "$out"
modes=(plain swap stack expression val-expression r13-from-r12 r12-from-r13)
for i in "${!modes[@]}"; do
    name=${modes[i]}
    gcc -O2 -g -fasynchronous-unwind-tables -fomit-frame-pointer -DMODE="$i" \
        -o "$name" "$here/main.c" "$src/leaf.c" "$here/work.S"
    "$record" record -N -q -e cpu-clock:u -F 499 --call-graph dwarf,8192 -o "$name.data" -- "./$name"
done
