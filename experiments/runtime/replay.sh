#!/usr/bin/env bash
set -euo pipefail
: "${PERF:?Set PERF to a build with libdw and libunwind}"
: "${REPO:=$(git rev-parse --show-toplevel)}"
export REPO PERF
for feature in libunwind libdw-dwarf-unwind; do
    "$PERF" version --build-options | grep -Eq "^ *$feature: *\\[ on"
done
source_dir=$(dirname "$(realpath "$0")")
replay_dir=$(mktemp -d /tmp/perf-runtime-replay.XXXXXX)
cp "$source_dir"/{ffi_matrix.c,split.c,touch.c,check.py} "$replay_dir/"
cd "$replay_dir"
printf 'Replay directory %s\n' "$replay_dir"
common=(-O2 -g -fno-optimize-sibling-calls)
gcc "${common[@]}" -fomit-frame-pointer ffi_matrix.c -lffi -o ffi-matrix
gcc "${common[@]}" -fno-omit-frame-pointer ffi_matrix.c -lffi -o ffi-matrix-fp
clang "${common[@]}" -fomit-frame-pointer split.c touch.c -o regular
clang "${common[@]}" -fomit-frame-pointer -fsanitize=safe-stack split.c touch.c -o safestack
names=()
sample() {
    local name=$1
    shift
    "${RECORD_PERF:-$PERF}" record --no-buildid-cache -e cpu-clock:u -F 499 \
        --call-graph dwarf,65528 -o "$name.data" -- "$@"
    names+=("$name")
}
for abi in sysv ms; do
    for route in direct call closure both; do
        sample "$abi-$route" ./ffi-matrix "$abi" "$route"
    done
done
sample ms-both-fp ./ffi-matrix-fp ms both
sample regular ./regular
sample safestack ./safestack
python3 check.py "${names[@]}" | tee results.txt
