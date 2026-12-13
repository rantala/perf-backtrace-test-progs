#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record a JIT code move or two functions sharing an address over time.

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

workload_args=()
case "$#:${1:-}:${2:-}" in
	0::) ;;
	1:--reuse: | 2:--reuse:--strict) workload_args+=(--reuse) ;;
	*) echo "Usage: $0 [--reuse [--strict]]" >&2; exit 2 ;;
esac

if [[ ! -x $workload ]]; then
	echo "Build the workload with make bin/jitmove" >&2
	exit 1
fi

record_path=$(command -v -- "$RECORD_PERF") || { echo "perf not found: $RECORD_PERF" >&2; exit 1; }
record_path=$(realpath -- "$record_path")
mkdir -p -- "$DATA"
run_dir=$(mktemp -d -- "$DATA/jitmove.XXXXXX")
echo "JIT recording directory: $run_dir"
(
	cd "$run_dir"
	# The workload timestamps its jitdump with CLOCK_MONOTONIC.
	"$record_path" record -q --clockid mono -e "$EVENT" -F "$FREQ" \
		--call-graph "dwarf,$STACK" -o jitmove.raw.data -- "$workload" "${workload_args[@]}" "$ROUNDS" > ranges.txt
	"$record_path" inject --jit -i jitmove.raw.data -o jitmove.jit.data
)
python3 tools/check_jitmove.py --perf "$PERF" "$@" "$run_dir/jitmove.jit.data" "$run_dir/ranges.txt"
