#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record a JIT code move or two functions sharing an address over time.
# Pass --tmp to place perf inject's generated jitted-*.so files directly in
# /tmp (exercising perf unwind-libdw.c's hardcoded "/tmp/jitted-" prefix check).
# Pass --header-extra N to extend the jitdump header by N bytes, or --extended
# (with --reuse) to verify 0, 8 and 4096 extra bytes produce identical .text,
# source-line mappings, and caller recovery.

set -euo pipefail

cd "$(dirname "$0")/.."
workload=$PWD/bin/jitmove
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
ROUNDS=${ROUNDS:-100}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}
DATA=${DATA:-data}

reuse=0
strict=0
use_tmp=0
extended=0
header_extra=""
while (( $# )); do
	case "$1" in
		--reuse) reuse=1 ;;
		--strict) strict=1 ;;
		--tmp) use_tmp=1 ;;
		--extended) extended=1 ;;
		--header-extra)
			if (( $# < 2 )); then
				echo "Usage: $0 [--reuse] [--strict] [--tmp] [--header-extra N | --extended]" >&2
				exit 2
			fi
			shift
			if ! [[ $1 =~ ^[0-9]+$ ]]; then
				echo "--header-extra requires a non-negative integer" >&2
				exit 2
			fi
			header_extra=$1
			;;
		*) echo "Usage: $0 [--reuse] [--strict] [--tmp] [--header-extra N | --extended]" >&2; exit 2 ;;
	esac
	shift
done

if (( extended )) && { (( ! reuse )) || [[ -n $header_extra ]]; }; then
	echo "--extended requires --reuse and cannot be combined with --header-extra" >&2
	exit 2
fi

if [[ ! -x $workload ]]; then
	echo "Build the workload with make bin/jitmove" >&2
	exit 1
fi

record_path=$(command -v -- "$RECORD_PERF") || { echo "perf not found: $RECORD_PERF" >&2; exit 1; }
record_path=$(realpath -- "$record_path")
mkdir -p -- "$DATA"
run_dir=$(mktemp -d -- "$DATA/jitmove.XXXXXX")
echo "JIT recording directory: $run_dir"

run_dir_abs=$(realpath -- "$run_dir")
range_files=()
cleanup() {
	if (( use_tmp )); then
		local rf pid
		for rf in "${range_files[@]}"; do
			if [ -f "$rf" ]; then
				pid=$(sed -n 's/^pid \([0-9][0-9]*\)$/\1/p' "$rf" | head -n 1 || true)
				if [ -n "$pid" ]; then
					rm -f -- /tmp/jitted-"$pid"-*.so /tmp/jit-"$pid".dump
				fi
			fi
		done
	fi
}
trap cleanup EXIT

run_one() {
	local sub=$1
	local extra=$2
	shift 2
	local out_dir=$run_dir_abs
	local -a wargs=()
	local -a cargs=()
	if [[ -n $sub ]]; then
		out_dir=$run_dir_abs/$sub
		mkdir -p -- "$out_dir"
	fi
	if (( reuse )); then
		wargs+=(--reuse)
		cargs+=(--reuse)
	fi
	if [[ -n $extra ]]; then
		wargs+=(--header-extra "$extra")
	fi
	if (( strict )); then
		cargs+=(--strict)
	fi
	cargs+=("$@")

	if (( use_tmp )); then
		# perf inject --jit writes jitted-<pid>-*.so next to the jit-<pid>.dump file;
		# running bin/jitmove with CWD=/tmp places both directly in /tmp.
		range_files+=("$out_dir/ranges.txt")
		(
			cd /tmp
			"$record_path" record -q --clockid mono -e "$EVENT" -F "$FREQ" \
				--call-graph "dwarf,$STACK" -o "$out_dir/jitmove.raw.data" \
				-- "$workload" "${wargs[@]}" "$ROUNDS" > "$out_dir/ranges.txt"
		)
		"$record_path" inject --jit -i "$out_dir/jitmove.raw.data" -o "$out_dir/jitmove.jit.data"
		python3 tools/check_jitmove.py --perf "$PERF" "${cargs[@]}" --require-tmp \
			"$out_dir/jitmove.jit.data" "$out_dir/ranges.txt"
	else
		(
			cd "$out_dir"
			# The workload timestamps its jitdump with CLOCK_MONOTONIC.
			"$record_path" record -q --clockid mono -e "$EVENT" -F "$FREQ" \
				--call-graph "dwarf,$STACK" -o jitmove.raw.data \
				-- "$workload" "${wargs[@]}" "$ROUNDS" > ranges.txt
			"$record_path" inject --jit -i jitmove.raw.data -o jitmove.jit.data
		)
		python3 tools/check_jitmove.py --perf "$PERF" "${cargs[@]}" \
			"$out_dir/jitmove.jit.data" "$out_dir/ranges.txt"
	fi
}

if (( extended )); then
	ref_elfs=$run_dir_abs/ref-elfs.txt
	echo "=== header-extra 0 ==="
	run_one extra-0 0 --save-elfs "$ref_elfs"
	for extra in 8 4096; do
		echo
		echo "=== header-extra $extra ==="
		run_one "extra-$extra" "$extra" --compare-elfs "$ref_elfs"
	done
else
	run_one "" "$header_extra"
fi
