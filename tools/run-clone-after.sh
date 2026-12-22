#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record bin/clone-after at the shared post-clone instruction and verify
# parent caller recovery alongside a 1-frame bounded stop in each child.

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
DATA=${DATA:-data}
ROUNDS=${ROUNDS:-8}
STACK=${STACK:-4096}

workload=bin/clone-after
if [[ ! -x $workload ]]; then
	echo "Build the workload with make bin/clone-after" >&2
	exit 1
fi

addr=$(nm "$workload" | awk '$3 == "cfi_clone_shared" { print $1 }')
if [[ -z $addr ]]; then
	echo "cfi_clone_shared not found in $workload" >&2
	exit 1
fi

mkdir -p -- "$DATA"
out=$(mktemp -d -- "$DATA/clone-after.XXXXXX")
echo "Recording in $out"
"$RECORD_PERF" record --no-buildid-cache -q -c 1 -e "mem:0x$addr:x" \
	--call-graph "dwarf,$STACK" -o "$out/perf.data" -- \
	"$workload" "$ROUNDS" > "$out/expected.txt"
python3 tools/check_clone_after.py --perf "$PERF" "$out/perf.data" "$out/expected.txt"
