#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record a JIT code move or two functions sharing an address over time.
# Pass --tmp to place perf inject's generated jitted-*.so files directly in
# /tmp (exercising perf unwind-libdw.c's hardcoded "/tmp/jitted-" prefix check).

set -euo pipefail

cd "$(dirname "$0")/.."
workload=$PWD/bin/jitmove
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
ROUNDS=${ROUNDS:-100}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}
DATA=${DATA:-data}

reuse=0
strict=0
use_tmp=0
for arg in "$@"; do
	case "$arg" in
		--reuse) reuse=1 ;;
		--strict) strict=1 ;;
		--tmp) use_tmp=1 ;;
		*) echo "Usage: $0 [--reuse] [--strict] [--tmp]" >&2; exit 2 ;;
	esac
done
if (( strict && !reuse )); then
	echo "Usage: $0 [--reuse] [--strict] [--tmp]" >&2
	exit 2
fi

workload_args=()
check_args=()
if (( reuse )); then
	workload_args+=(--reuse)
	check_args+=(--reuse)
fi
if (( strict )); then
	check_args+=(--strict)
fi

if [[ ! -x $workload ]]; then
	echo "Build the workload with make bin/jitmove" >&2
	exit 1
fi

record_path=$(command -v -- "$RECORD_PERF") || { echo "perf not found: $RECORD_PERF" >&2; exit 1; }
record_path=$(realpath -- "$record_path")
mkdir -p -- "$DATA"
run_dir=$(mktemp -d -- "$DATA/jitmove.XXXXXX")
echo "JIT recording directory: $run_dir"

run_dir_abs=$(realpath -- "$run_dir")
cleanup() {
	if (( use_tmp )); then
		local pid=""
		if [ -f "$run_dir_abs/ranges.txt" ]; then
			pid=$(sed -n 's/^pid \([0-9][0-9]*\)$/\1/p' "$run_dir_abs/ranges.txt" | head -n 1 || true)
		fi
		if [ -n "$pid" ]; then
			rm -f -- /tmp/jitted-"$pid"-*.so /tmp/jit-"$pid".dump
		fi
	fi
}
trap cleanup EXIT

if (( use_tmp )); then
	# perf inject --jit writes jitted-<pid>-*.so next to the jit-<pid>.dump file;
	# running bin/jitmove with CWD=/tmp places both directly in /tmp.
	(
		cd /tmp
		"$record_path" record -q --clockid mono -e "$EVENT" -F "$FREQ" \
			--call-graph "dwarf,$STACK" -o "$run_dir_abs/jitmove.raw.data" \
			-- "$workload" "${workload_args[@]}" "$ROUNDS" > "$run_dir_abs/ranges.txt"
	)
	"$record_path" inject --jit -i "$run_dir_abs/jitmove.raw.data" -o "$run_dir_abs/jitmove.jit.data"
	python3 tools/check_jitmove.py --perf "$PERF" "${check_args[@]}" --require-tmp \
		"$run_dir_abs/jitmove.jit.data" "$run_dir_abs/ranges.txt"
else
	(
		cd "$run_dir"
		# The workload timestamps its jitdump with CLOCK_MONOTONIC.
		"$record_path" record -q --clockid mono -e "$EVENT" -F "$FREQ" \
			--call-graph "dwarf,$STACK" -o jitmove.raw.data -- "$workload" "${workload_args[@]}" "$ROUNDS" > ranges.txt
		"$record_path" inject --jit -i jitmove.raw.data -o jitmove.jit.data
	)
	python3 tools/check_jitmove.py --perf "$PERF" "${check_args[@]}" "$run_dir/jitmove.jit.data" "$run_dir/ranges.txt"
fi
