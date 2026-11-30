#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record every program in bin/ with DWARF callchains and compare the
# libunwind and libdw unwinders on the same perf.data.
#
#   PERF=/path/to/perf tools/run.sh [program...]
#
# PERF must be built with both libunwind and libdw support. Set
# LD_LIBRARY_PATH as needed for a libunwind outside the system paths.

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
ROUNDS=${ROUNDS:-200}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}

if [ $# -eq 0 ]; then
	for f in bin/*; do
		case $f in *.so) ;; *) set -- "$@" "${f#bin/}" ;; esac
	done
fi

mkdir -p data
for p in "$@"; do
	"$PERF" record -q -e "$EVENT" -F "$FREQ" --call-graph "dwarf,$STACK" \
		-o "data/$p.data" -- "bin/$p" "$ROUNDS" 2>/dev/null
done

data=()
for p in "$@"; do
	data+=("data/$p.data")
done
./tools/compare.py --perf "$PERF" "${data[@]}"
