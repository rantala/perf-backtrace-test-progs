#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Compare separate DWARF, kernel frame pointer and deferred frame pointer runs.
set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
DATA=${DATA:-data}/defer
mkdir -p -- "$DATA"
if [ "$#" -eq 0 ]; then
	set -- c-gcc-O2-fp
fi

for p in "$@"; do
	# Keep recording and replay for one program mutually exclusive.
	exec 9>>"$DATA/$p.lock"
	flock -n 9 || { echo "Recording set in use: $p" >&2; exit 1; }
	if [ -z "${NORECORD:-}" ]; then
		rm -f -- "$DATA/$p.complete"
		for mode in dwarf fp fp,defer; do
			graph=$mode
			if [ "$mode" = dwarf ]; then graph="dwarf,${STACK:-65528}"; fi
			"${RECORD_PERF:-$PERF}" record -q -e "${EVENT:-cycles:u}" -F "${FREQ:-997}" \
				--call-graph "$graph" -o "$DATA/$p.$mode.data" -- "bin/$p" "${ROUNDS:-20}"
		done
		touch -- "$DATA/$p.complete"
	fi
	python3 tools/check_defer.py --perf "$PERF" "$DATA/$p"
done
