#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Positive --symfs replay harness (hierarchy and flat layouts):
#   1. Builds two unstripped c_shlib workloads (.eh_frame control and
#      .debug_frame-only so dso__symsrc_filename stays unset) into a
#      temporary directory.
#   2. Records both with --no-buildid-cache, copies the binaries into
#      hierarchical and flat symfs roots, and removes the live paths.
#   3. Replays each with an empty --buildid-dir and --symfs (hierarchy,
#      plus ",flat" when perf script supports it).

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
CC=${CC:-gcc}
ROUNDS=${ROUNDS:-40}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cpu-clock:u}
DATA=${DATA:-data}

mkdir -p -- "$DATA"
dir=$(mktemp -d -- "$DATA/symfs.XXXXXX")
abs_dir=$(realpath -- "$dir")
work_prefix="$abs_dir/run"
symfs_hier="$abs_dir/symfs-hier"
symfs_flat="$abs_dir/symfs-flat"
mkdir -p -- "$work_prefix" "$symfs_hier$work_prefix" "$symfs_flat"

build_variant() {
	local tag=$1
	shift
	"$CC" -O2 -g "$@" -fPIC -shared -Wl,--build-id=sha1 \
		-Wl,-soname,"libwork-symfs-${tag}.so" \
		-o "$work_prefix/libwork-symfs-${tag}.so" src/c/libwork.c
	# shellcheck disable=SC2016  # $ORIGIN is for the linker, not the shell.
	"$CC" -O2 -g "$@" -pthread -Wl,--build-id=sha1 \
		-o "$work_prefix/workload-${tag}" src/c/workload.c \
		-L"$work_prefix" -l:"libwork-symfs-${tag}.so" -Wl,-rpath,'$ORIGIN'
}

build_variant eh
build_variant dbg -fno-asynchronous-unwind-tables -fno-unwind-tables

for tag in eh dbg; do
	"$RECORD_PERF" record --no-buildid-cache -q -e "$EVENT" -F "$FREQ" \
		--call-graph "dwarf,$STACK" -o "$abs_dir/${tag}.c_shlib.data" -- \
		"$work_prefix/workload-${tag}" "$ROUNDS" c_shlib
done

cp -a "$work_prefix"/. "$symfs_hier$work_prefix/"
cp -a "$work_prefix"/. "$symfs_flat/"
rm -rf -- "$work_prefix"

SKIP_FLAT=${SKIP_FLAT:-0}
have_flat=0
script_help=$("$PERF" script -h 2>&1 || true)
if grep -q 'directory\[,layout\]' <<<"$script_help"; then
	have_flat=1
fi
if (( ! have_flat )) && [[ $SKIP_FLAT != 1 ]]; then
	echo "perf script does not advertise ,flat; set SKIP_FLAT=1 to skip the flat replay" >&2
	exit 1
fi

echo "Recordings and symfs roots saved in $abs_dir"

status=0
for tag in eh dbg; do
	recording="$abs_dir/${tag}.c_shlib.data"
	extra=()
	if [[ $tag == dbg ]]; then
		# libunwind builds without .debug_frame support can stop at spin.
		extra+=(--allow-libunwind-prefix)
	fi
	cache_hier="$abs_dir/empty-cache-${tag}-hier"
	mkdir -p -- "$cache_hier"
	echo
	echo "=== ${tag}: hierarchy --symfs ==="
	./tools/compare.py --perf "$PERF" --buildid-dir "$cache_hier" \
		--symfs "$symfs_hier" --scenario c_shlib "${extra[@]}" "$recording" || status=1
	if (( have_flat )); then
		cache_flat="$abs_dir/empty-cache-${tag}-flat"
		mkdir -p -- "$cache_flat"
		echo
		echo "=== ${tag}: flat --symfs ==="
		./tools/compare.py --perf "$PERF" --buildid-dir "$cache_flat" \
			--symfs "$symfs_flat,flat" --scenario c_shlib "${extra[@]}" "$recording" || status=1
	fi
done

if (( ! have_flat )); then
	echo "Skipping flat --symfs: $PERF script does not advertise ,flat" >&2
fi

exit "$status"
