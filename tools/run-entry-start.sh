#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Reproduces process-entry unwinding at _start (endbr64, where startup CFI
# still describes a return address at [rsp]) vs _start+4 (where RIP is marked
# undefined), using short (256 B) and full (65,528 B) stack dumps. Each
# breakpoint gets its own recording. Every sample must unwind to exactly
# _start: [rsp] holds argc, not a return address. The scenarios are
# entry_start for _start and entry_start_next for _start+4.
#
# EXPECT_CURRENT=1 checks the known current behavior at _start instead
# (compare.py --expect-current), and leaves libdw out of the optional
# libunwind comparison below.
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

compare_args=()
libunwind_args=(--with-libdw)
if [ -n "${EXPECT_CURRENT:-}" ]; then
	compare_args=(--expect-current)
	libunwind_args=()
fi

status=0
for stack in 256 65528; do
	for point in "entry_start:$start_hex" "entry_start_next:$next_hex"; do
		scenario=${point%%:*}
		out="$dir/entry-$stack.$scenario.data"
		"$RECORD_PERF" record --no-buildid-cache -q -c 1 -e "mem:0x${point#*:}:x" \
			--call-graph "dwarf,$stack" -o "$out" -- "$BIN" 1
		count=$("$PERF" script --hide-call-graph -i "$out" -F ip | wc -l)
		if [ "$count" -lt 1 ]; then
			echo "Expected a breakpoint sample in $out" >&2
			status=1
			continue
		fi
		echo
		echo "=== STACK=$stack $scenario ($out, $count samples) ==="
		./tools/compare.py --perf "$PERF" --no-inline --scenario "$scenario" \
			"${compare_args[@]}" "$out" || status=$?
		if [ -n "${RUST_LIB:-}" ] && [ -n "${REF_LIB:-}" ]; then
			./tools/compare_libunwind.py --perf "$PERF" \
				--rust-lib "$RUST_LIB" --ref-lib "$REF_LIB" \
				"${libunwind_args[@]}" --no-buildid-cache --scenario "$scenario" "$out" || status=$?
		fi
	done
done
exit "$status"
