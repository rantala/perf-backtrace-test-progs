#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Container-style --symfs and stale .build-id replay harness:
#   1. Builds two versions (A and B) of a stripped C workload and
#      split-debuginfo shared library at the exact same virtual path under
#      two symfs roots. Only an unsampled pad function differs, so the
#      build IDs differ while every workload function keeps its address
#      and CFI: B's files would silently yield A's callers if perf used them.
#   2. Records version A with --no-buildid-cache and removes the live files.
#   3. Replays with:
#        - matching --symfs (A) and an empty build-ID cache (must pass c_shlib),
#        - mismatched --symfs (B) and an empty build-ID cache,
#        - no --symfs and a cache holding A's unstripped files under A's
#          build IDs (positive control: must pass c_shlib),
#        - no --symfs and a cache holding B's files under A's build IDs.
#      Neither replay with B's files may name a workload function or
#      change any sample's callers compared with the corresponding
#      empty symfs or cache.
#
# Optional: set RUST_LIB and REF_LIB to also run tools/compare_libunwind.py.

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
CC=${CC:-gcc}
OBJCOPY=${OBJCOPY:-objcopy}
ROUNDS=${ROUNDS:-40}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cpu-clock:u}
DATA=${DATA:-data}

mkdir -p "$DATA"
dir=$(mktemp -d "$DATA/stale-buildid.XXXXXX")
abs_dir=$(realpath "$dir")
work_prefix="$abs_dir/run"
symfs_a="$abs_dir/symfs-a"
symfs_b="$abs_dir/symfs-b"
symfs_none="$abs_dir/symfs-none"
good_cache="$abs_dir/good-buildid-cache"
stale_cache="$abs_dir/stale-buildid-cache"
empty_cache="$abs_dir/empty-buildid-cache"
mkdir -p "$work_prefix" "$symfs_a$work_prefix" "$symfs_b$work_prefix" "$symfs_none" \
	"$good_cache" "$stale_cache" "$empty_cache"

build_version() {
	local outdir=$1 tag=$2 pad_extra=$3
	"$CC" -O2 -g -fno-asynchronous-unwind-tables -fno-unwind-tables \
		-fPIC -shared -Wl,--build-id=sha1 -Wl,-soname,libwork-stale.so \
		-o "$outdir/libwork-stale.so" \
		src/c/libwork.c -x c - <<EOF
unsigned long stale_pad_${tag}(unsigned long x) { return x + ${pad_extra}UL; }
EOF
	cp -a "$outdir/libwork-stale.so" "$outdir/libwork-stale.so.full"
	"$OBJCOPY" --only-keep-debug "$outdir/libwork-stale.so" "$outdir/libwork-stale.so.debug"
	"$OBJCOPY" --strip-debug --add-gnu-debuglink="$outdir/libwork-stale.so.debug" "$outdir/libwork-stale.so"

	# shellcheck disable=SC2016  # $ORIGIN is for the linker, not the shell.
	"$CC" -O2 -g -fno-asynchronous-unwind-tables -fno-unwind-tables \
		-pthread -Wl,--build-id=sha1 -o "$outdir/workload" \
		src/c/workload.c -x c - -L"$outdir" -l:libwork-stale.so -Wl,-rpath,'$ORIGIN' <<EOF
unsigned long stale_exe_pad_${tag}(unsigned long x) { return x + ${pad_extra}UL; }
EOF
	cp -a "$outdir/workload" "$outdir/workload.full"
	"$OBJCOPY" --only-keep-debug "$outdir/workload" "$outdir/workload.debug"
	"$OBJCOPY" --strip-debug --add-gnu-debuglink="$outdir/workload.debug" "$outdir/workload"
}

build_id() {
	readelf -n "$1" | awk '/Build ID:/ && !id { id = $3 } END { print id }'
}

# Build version A and version B with different code and distinct build IDs.
build_version "$symfs_a$work_prefix" 1 17
build_version "$symfs_b$work_prefix" 2 99

bid_a_exe=$(build_id "$symfs_a$work_prefix/workload")
bid_b_exe=$(build_id "$symfs_b$work_prefix/workload")
bid_a_dso=$(build_id "$symfs_a$work_prefix/libwork-stale.so")
bid_b_dso=$(build_id "$symfs_b$work_prefix/libwork-stale.so")

if [ "$bid_a_exe" = "$bid_b_exe" ] || [ "$bid_a_dso" = "$bid_b_dso" ]; then
	echo "Expected distinct build IDs between version A and B" >&2
	exit 1
fi

# Run version A from $work_prefix, record, then remove the live files so replay
# must use --symfs or the build-ID cache.
cp -a "$symfs_a$work_prefix"/. "$work_prefix/"
recording="$abs_dir/version-a.c_shlib.data"
"$RECORD_PERF" record --no-buildid-cache -q -e "$EVENT" -F "$FREQ" \
	--call-graph "dwarf,$STACK" -o "$recording" -- \
	"$work_prefix/workload" "$ROUNDS" c_shlib
rm -rf "$work_prefix"

# Store an unstripped file, with its symbols and .debug_frame, in a build-ID
# cache under the given build ID.
install_cached() {
	local cache=$1 bid=$2 target=$3
	local pfx=${bid:0:2} rest=${bid:2}
	mkdir -p "$cache/.build-id/$pfx"
	cp -a "$target.full" "$cache/.build-id/$pfx/$rest"
}
install_cached "$good_cache" "$bid_a_exe" "$symfs_a$work_prefix/workload"
install_cached "$good_cache" "$bid_a_dso" "$symfs_a$work_prefix/libwork-stale.so"
# A deliberately stale cache: A's build IDs map to B's binary and DSO.
install_cached "$stale_cache" "$bid_a_exe" "$symfs_b$work_prefix/workload"
install_cached "$stale_cache" "$bid_a_dso" "$symfs_b$work_prefix/libwork-stale.so"

echo "Recording and symfs roots saved in $abs_dir"
echo "Build IDs: exe A=$bid_a_exe B=$bid_b_exe; dso A=$bid_a_dso B=$bid_b_dso"

# replay OUT CACHE [ARG...]: save one replay for check_stale_buildid.py.
replay() {
	local out=$1 cache=$2
	shift 2
	if ! env DEBUGINFOD_URLS= PERF_CONFIG=/dev/null "$PERF" --buildid-dir "$cache" \
		script --ns --no-inline -i "$recording" -F tid,time,ip,sym,dso "$@" >"$out"; then
		echo "ERROR: perf script failed for $out" >&2
		return 1
	fi
}

status=0
echo
echo "=== 1. Matching --symfs (A) with empty build-ID cache ==="
./tools/compare.py --perf "$PERF" --buildid-dir "$empty_cache" \
	--symfs "$symfs_a" --no-inline --scenario c_shlib "$recording" || status=$?

# Identify spin samples independently of either unwinder and both caches.
sampled="$abs_dir/sampled.out"
replay "$sampled" "$empty_cache" --symfs "$symfs_a" --hide-call-graph

for style in libunwind libdw; do
	echo
	echo "=== 2. Mismatched --symfs (B) with empty build-ID cache ($style) ==="
	out="$abs_dir/symfs-b.$style.out"
	control="$abs_dir/symfs-none.$style.out"
	if ! replay "$out" "$empty_cache" --unwind-style="$style" --symfs "$symfs_b" ||
		! replay "$control" "$empty_cache" --unwind-style="$style" --symfs "$symfs_none" ||
		! python3 tools/check_stale_buildid.py "$sampled" "$control" "$out"; then
		status=1
	fi

	echo
	echo "=== 3. Build-ID caches without --symfs ($style) ==="
	# The recorded paths no longer exist, so the cache is the only source.
	good="$abs_dir/good-cache.$style.out"
	stale="$abs_dir/stale-cache.$style.out"
	control="$abs_dir/empty-cache.$style.out"
	if ! replay "$good" "$good_cache" --unwind-style="$style" ||
		! replay "$stale" "$stale_cache" --unwind-style="$style" ||
		! replay "$control" "$empty_cache" --unwind-style="$style" ||
		! python3 tools/check_stale_buildid.py "$sampled" "$control" "$stale" --good "$good"; then
		status=1
	fi
done

if [ -n "${RUST_LIB:-}" ] && [ -n "${REF_LIB:-}" ]; then
	echo
	echo "=== 4. Rust vs C libunwind on matching --symfs (A) ==="
	./tools/compare_libunwind.py --perf "$PERF" --rust-lib "$RUST_LIB" --ref-lib "$REF_LIB" \
		--symfs "$symfs_a" --no-buildid-cache --with-libdw --scenario c_shlib "$recording" || status=$?
fi

exit "$status"
