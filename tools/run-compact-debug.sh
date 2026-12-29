#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record compact-mold-{control,compact,split,compact-split} with an isolated
# empty build-ID cache and compare inline callers and source lines across
# addr2line.style backends (tools/check_compact_debug.py).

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

python3 tools/check_compact_debug.py --check-binaries bin
mkdir -p -- "$DATA"

cache=$(mktemp -d)
trap 'rm -rf -- "$cache"' EXIT

variants=(control compact split compact-split)
recordings=()
for v in "${variants[@]}"; do
	name="compact-mold-$v"
	out="$DATA/$name.compact_debug.data"
	if [ -z "${NORECORD:-}" ]; then
		"$RECORD_PERF" record -q -e "$EVENT" -F "$FREQ" --call-graph "dwarf,$STACK" \
			--no-buildid-cache -o "$out" -- "bin/$name" "$ROUNDS" compact_debug
	fi
	recordings+=("$out")
done

python3 tools/check_compact_debug.py --perf "$PERF" --unwind-style "$UNWIND_STYLE" \
	--styles "$STYLES" --buildid-dir "$cache" "${recordings[@]}"
