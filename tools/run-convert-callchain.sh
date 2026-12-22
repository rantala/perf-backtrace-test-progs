#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record DWARF callchains (c-gcc-O2 c_shlib and c_signal by default, or the
# listed programs) and check perf inject --convert-callchain parity against
# direct replay for both libunwind and libdw.

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
INJECT_PERF=${INJECT_PERF:-$PERF}
ROUNDS=${ROUNDS:-40}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}
DATA=${DATA:-data}

mkdir -p -- "$DATA"
out=$(mktemp -d -- "$DATA/convert-callchain.XXXXXX")
echo "Recordings saved in $out"

recordings=()
if [ "$#" -eq 0 ]; then
	if [[ ! -x bin/c-gcc-O2 ]]; then
		echo "Build the workload with make bin/c-gcc-O2" >&2
		exit 1
	fi
	for scenario in c_shlib c_signal; do
		data="$out/c-gcc-O2.${scenario}.data"
		"$RECORD_PERF" record --no-buildid-cache -q -e "$EVENT" -F "$FREQ" \
			--call-graph "dwarf,$STACK" -o "$data" -- bin/c-gcc-O2 "$ROUNDS" "$scenario"
		recordings+=("$data")
	done
else
	for p in "$@"; do
		if [[ -z $p || $p == */* || $p == ".." || $p == "." ]]; then
			echo "Invalid program name: $p" >&2
			exit 2
		fi
		if [[ ! -x "bin/$p" ]]; then
			echo "Build the workload with make bin/$p" >&2
			exit 1
		fi
		data="$out/${p}.data"
		"$RECORD_PERF" record --no-buildid-cache -q -e "$EVENT" -F "$FREQ" \
			--call-graph "dwarf,$STACK" -o "$data" -- "bin/$p" "$ROUNDS"
		recordings+=("$data")
	done
fi

python3 tools/check_convert_callchain.py --perf "$PERF" --inject-perf "$INJECT_PERF" "${recordings[@]}"
