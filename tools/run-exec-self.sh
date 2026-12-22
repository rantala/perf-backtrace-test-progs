#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record bin/exec-self (with a pre-exec low mapping of /proc/self/exe, or
# --direct as a control) and verify exact caller addresses on replay.

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
DATA=${DATA:-data}
ROUNDS=${ROUNDS:-40}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}

direct=0
for arg in "$@"; do
	case "$arg" in
		--direct) direct=1 ;;
		*) echo "Usage: $0 [--direct]" >&2; exit 2 ;;
	esac
done

workload=bin/exec-self
if [[ ! -x $workload ]]; then
	echo "Build the workload with make bin/exec-self" >&2
	exit 1
fi

args=()
prefix=exec-self
if (( direct )); then
	args+=(--direct)
	prefix=exec-self-direct
fi
args+=("$ROUNDS")

mkdir -p -- "$DATA"
out=$(mktemp -d -- "$DATA/${prefix}.XXXXXX")
echo "Recording in $out"
"${RECORD_PERF:-$PERF}" record --no-buildid-cache -q -e "$EVENT" -F "$FREQ" \
	--call-graph "dwarf,$STACK" -o "$out/perf.data" -- \
	"$workload" "${args[@]}" > "$out/expected.txt"
python3 tools/check_exec_self.py --perf "$PERF" "$out/perf.data" "$out/expected.txt"
