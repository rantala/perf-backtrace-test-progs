#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record bin/dwp-mixed and bin/dwp-mixed-loose and check that inline source
# files and line numbers from the .dwp package match the loose .dwo control.

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
ROUNDS=${ROUNDS:-40}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}
DATA=${DATA:-data}
STYLES=${STYLES:-libdw,llvm,addr2line}
UNWIND_STYLE=${UNWIND_STYLE:-libdw}

for bin in bin/dwp-mixed bin/dwp-mixed-loose; do
	if [[ ! -x $bin ]]; then
		echo "Build the workload with make bin/dwp-mixed bin/dwp-mixed-loose" >&2
		exit 1
	fi
done
python3 tools/check_dwp.py --check-binaries bin/dwp-mixed bin/dwp-mixed-loose

mkdir -p -- "$DATA"
out=$(mktemp -d -- "$DATA/dwp-mixed.XXXXXX")
empty_cache=$out/empty-buildid
mkdir -p -- "$empty_cache"
echo "Recordings saved in $out"

for name in dwp-mixed dwp-mixed-loose; do
	"$RECORD_PERF" record --no-buildid-cache -q -e "$EVENT" -F "$FREQ" \
		--call-graph "dwarf,$STACK" -o "$out/${name}.data" -- "bin/${name}" "$ROUNDS"
done

python3 tools/check_dwp.py --perf "$PERF" --unwind-style "$UNWIND_STYLE" \
	--styles "$STYLES" --buildid-dir "$empty_cache" \
	"$out/dwp-mixed.data" "$out/dwp-mixed-loose.data"
