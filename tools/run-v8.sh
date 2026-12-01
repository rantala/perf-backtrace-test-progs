#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record one V8 process and compare the raw and JIT-injected recordings.

set -euo pipefail

cd "$(dirname "$0")/.."
workload=$PWD/src/v8/workload.js
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
NODE=${NODE:-node}
ROUNDS=${ROUNDS:-200}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}
DATA=${DATA:-data}

# Resolve executable paths before entering the directory where V8 logs code.
node_path=$(command -v -- "$NODE") || { echo "Node.js not found: $NODE" >&2; exit 1; }
record_path=$(command -v -- "$RECORD_PERF") || { echo "perf not found: $RECORD_PERF" >&2; exit 1; }
node_path=$(realpath -- "$node_path")
record_path=$(realpath -- "$record_path")

mkdir -p -- "$DATA"
run_dir=$(mktemp -d -- "$DATA/v8.XXXXXX")
echo "V8 recording directory: $run_dir"
(
	cd "$run_dir"
	# V8's jitdump timestamps use CLOCK_MONOTONIC.
	"$record_path" record -q --clockid mono -e "$EVENT" -F "$FREQ" \
		--call-graph "dwarf,$STACK" -o v8.raw.data -- "$node_path" \
		--perf-prof --perf-prof-unwinding-info --no-turbo-inlining \
		--allow-natives-syntax "$workload" "$ROUNDS"
	"$record_path" inject --jit -i v8.raw.data -o v8.jit.data
)
./tools/compare.py --perf "$PERF" --v8 --examples 0 --patterns 3 \
	"$run_dir/v8.raw.data" "$run_dir/v8.jit.data"
