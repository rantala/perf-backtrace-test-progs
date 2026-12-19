#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
DATA=${DATA:-data}
mkdir -p -- "$DATA"
out=$(mktemp -d -- "$DATA/same-address.XXXXXX")
echo "Recording in $out"
# shellcheck disable=SC2016  # The recorded shell expands $1, $2 and $!.
"${RECORD_PERF:-$PERF}" record -q -e "${EVENT:-cycles:u}" -F "${FREQ:-997}" \
	--call-graph "dwarf,${STACK:-65528}" -o "$out/perf.data" -- bash -c '
	bin/same-address-a "$2" > "$1/a.range" &
	a=$!
	bin/same-address-b "$2" > "$1/b.range" &
	b=$!
	status=0
	wait "$a" || status=$?
	wait "$b" || status=$?
	exit "$status"
' bash "$out" "${ROUNDS:-100}"
python3 tools/check_same_address.py --perf "$PERF" "$out"
