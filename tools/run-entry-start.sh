#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Reproduces process-entry unwinding at _start (endbr64, where startup CFI
# still describes a return address at [rsp]) vs _start+4 (where RIP is marked
# undefined), using short (256 B) and full (65,528 B) stack dumps.
#
# Optional: set RUST_LIB and REF_LIB to compare Rust and C libunwind directly.

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
BIN=${BIN:-bin/c-gcc-O2-static}
DATA=${DATA:-data}

if [ ! -x "$BIN" ]; then
	echo "Missing executable $BIN (run 'make $BIN' first)" >&2
	exit 1
fi

start_hex=$(nm "$BIN" | awk '$3 == "_start" && !a { a = $1 } END { print a }')
if [ -z "$start_hex" ]; then
	echo "Cannot find _start symbol in $BIN" >&2
	exit 1
fi
next_hex=$(printf '%x' $((0x$start_hex + 4)))

mkdir -p "$DATA"
dir=$(mktemp -d "$DATA/entry-start.XXXXXX")
echo "Recording _start (0x$start_hex) and _start+4 (0x$next_hex) of $BIN into $dir"

status=0
for stack in 256 65528; do
	out="$dir/entry-$stack.data"
	"$RECORD_PERF" record --no-buildid-cache -q -c 1 \
		-e "mem:0x$start_hex:x" -e "mem:0x$next_hex:x" \
		--call-graph "dwarf,$stack" -o "$out" -- "$BIN" 1
	count=$("$PERF" script --hide-call-graph -i "$out" -F ip | wc -l)
	if [ "$count" -lt 2 ]; then
		echo "Expected at least 2 breakpoint samples in $out, got $count" >&2
		status=1
		continue
	fi
	echo
	echo "=== STACK=$stack ($out, $count samples) ==="
	./tools/compare.py --perf "$PERF" --no-inline "$out" || status=$?
	if [ -n "${RUST_LIB:-}" ] && [ -n "${REF_LIB:-}" ]; then
		./tools/compare_libunwind.py --perf "$PERF" \
			--rust-lib "$RUST_LIB" --ref-lib "$REF_LIB" \
			--with-libdw --no-buildid-cache "$out" || status=$?
	fi
done
exit "$status"
