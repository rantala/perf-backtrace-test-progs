#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
DATA=${DATA:-data}
prefix=same-address
for arg in "$@"; do
	case "$arg" in
		--debugframe) prefix=same-address-debugframe ;;
		*) echo "Usage: $0 [--debugframe]" >&2; exit 2 ;;
	esac
done
if [[ ! -x "bin/${prefix}-a" || ! -x "bin/${prefix}-b" ]]; then
	echo "Build the workloads with make same-address" >&2
	exit 1
fi
mkdir -p -- "$DATA"
out=$(mktemp -d -- "$DATA/${prefix}.XXXXXX")
printf '%s\n' "$prefix" > "$out/prefix"
echo "Recording in $out"
# shellcheck disable=SC2016  # The recorded shell expands $1, $2, $3 and $!.
"${RECORD_PERF:-$PERF}" record -q -e "${EVENT:-cycles:u}" -F "${FREQ:-997}" \
	--call-graph "dwarf,${STACK:-65528}" -o "$out/perf.data" -- bash -c '
	"bin/$3-a" "$2" > "$1/a.range" &
	a=$!
	"bin/$3-b" "$2" > "$1/b.range" &
	b=$!
	status=0
	wait "$a" || status=$?
	wait "$b" || status=$?
	exit "$status"
' bash "$out" "${ROUNDS:-100}" "$prefix"
python3 tools/check_same_address.py --perf "$PERF" "$out"
