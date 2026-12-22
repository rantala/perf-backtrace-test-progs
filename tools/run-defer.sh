#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Compare separate DWARF, kernel frame pointer and deferred frame pointer runs.
set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
DATA=${DATA:-data}/defer
mkdir -p -- "$DATA"
scenario=${SCENARIO:-}
workload_args=("${ROUNDS:-20}")
check_args=()
case $scenario in
	"") if [ "$#" -eq 0 ]; then set -- c-gcc-O2-fp; fi ;;
	c_shlib)
		if [ "$#" -eq 0 ]; then set -- c-clang-O2-fp; fi
		workload_args+=("$scenario")
		check_args+=(--scenario "$scenario")
		;;
	*) echo "Unknown deferred scenario: $scenario" >&2; exit 2 ;;
esac

for p in "$@"; do
	prefix=$DATA/$p${scenario:+.$scenario}
	# Keep recording and replay for one program mutually exclusive.
	exec 9>>"$prefix.lock"
	flock -n 9 || { echo "Recording set in use: $p" >&2; exit 1; }
	if [ -z "${NORECORD:-}" ]; then
		rm -f -- "$prefix.complete"
		for mode in dwarf fp fp,defer; do
			graph=$mode
			if [ "$mode" = dwarf ]; then graph="dwarf,${STACK:-65528}"; fi
			"${RECORD_PERF:-$PERF}" record -q --all-user -e "${EVENT:-cycles:u}" -F "${FREQ:-997}" \
				--call-graph "$graph" -o "$prefix.$mode.data" -- "bin/$p" "${workload_args[@]}"
		done
		touch -- "$prefix.complete"
	fi
	python3 tools/check_defer.py --perf "$PERF" "${check_args[@]}" "$prefix"
done
