#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Container-style --symfs and stale .build-id replay harness:
#   1. Builds two distinct versions (A and B) of a stripped C workload and
#      split-debuginfo shared library at the exact same virtual path under
#      two symfs roots.
#   2. Records version A with --no-buildid-cache.
#   3. Replays with:
#        - matching --symfs (A) and empty PERF_BUILDID_DIR (must pass c_shlib),
#        - stale .build-id cache containing version B's file under version A's
#          build ID (must be rejected; exercises build-id-debug-file-match),
#        - mismatched --symfs (B) and empty PERF_BUILDID_DIR (must not silently
#          recover version A's callers from version B's wrong binary).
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
stale_cache="$abs_dir/stale-buildid-cache"
empty_cache="$abs_dir/empty-buildid-cache"
mkdir -p "$work_prefix" "$symfs_a$work_prefix" "$symfs_b$work_prefix" "$stale_cache" "$empty_cache"

build_version() {
	local outdir=$1 tag=$2 pad_extra=$3
	"$CC" -O2 -g -fno-asynchronous-unwind-tables -fno-unwind-tables \
		-fPIC -shared -Wl,--build-id=sha1 -Wl,-soname,libwork-stale.so \
		-D"STALE_TAG=$tag" -o "$outdir/libwork-stale.so" \
		src/c/libwork.c -x c - <<EOF
unsigned long stale_pad_${tag}(unsigned long x) { return x + ${pad_extra}UL; }
EOF
	"$OBJCOPY" --only-keep-debug "$outdir/libwork-stale.so" "$outdir/libwork-stale.so.debug"
	"$OBJCOPY" --strip-debug --add-gnu-debuglink="$outdir/libwork-stale.so.debug" "$outdir/libwork-stale.so"

	"$CC" -O2 -g -fno-asynchronous-unwind-tables -fno-unwind-tables \
		-pthread -Wl,--build-id=sha1 -o "$outdir/workload" \
		src/c/workload.c -x c - -L"$outdir" -l:libwork-stale.so -Wl,-rpath,'$ORIGIN' <<EOF
unsigned long stale_exe_pad_${tag}(unsigned long x) { return x + ${pad_extra}UL; }
EOF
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
# must use --symfs or PERF_BUILDID_DIR.
cp -a "$symfs_a$work_prefix"/. "$work_prefix/"
recording="$abs_dir/version-a.c_shlib.data"
"$RECORD_PERF" record --no-buildid-cache -q -e "$EVENT" -F "$FREQ" \
	--call-graph "dwarf,$STACK" -o "$recording" -- \
	"$work_prefix/workload" "$ROUNDS" c_shlib
rm -rf "$work_prefix"

# Populate a deliberately stale build-ID cache: map A's build ID to B's binary/DSO.
install_stale() {
	local bid=$1 target=$2
	local pfx=${bid:0:2} rest=${bid:2}
	mkdir -p "$stale_cache/.build-id/$pfx"
	cp -a "$target" "$stale_cache/.build-id/$pfx/$rest"
	cp -a "$target.debug" "$stale_cache/.build-id/$pfx/$rest.debug"
}
install_stale "$bid_a_exe" "$symfs_b$work_prefix/workload"
install_stale "$bid_a_dso" "$symfs_b$work_prefix/libwork-stale.so"

echo "Recording and symfs roots saved in $abs_dir"
echo "Build IDs: exe A=$bid_a_exe B=$bid_b_exe; dso A=$bid_a_dso B=$bid_b_dso"

status=0
echo
echo "=== 1. Matching --symfs (A) with empty build-ID cache ==="
./tools/compare.py --perf "$PERF" --buildid-dir "$empty_cache" \
	--symfs "$symfs_a" --no-inline --scenario c_shlib "$recording" || status=$?

echo
echo "=== 2. Mismatched --symfs (B) with empty build-ID cache (expected to fail) ==="
if ./tools/compare.py --perf "$PERF" --buildid-dir "$empty_cache" \
	--symfs "$symfs_b" --no-inline --scenario c_shlib "$recording"; then
	echo "ERROR: mismatched --symfs (B) unexpectedly passed c_shlib" >&2
	status=1
fi

echo
echo "=== 3. Stale build-ID cache (A's ID -> B's files) with --symfs (A) ==="
# The stale cache must be rejected: replaying the same recording with it must
# not change the output compared with the control cache and the matching
# symfs. The control cache is the one used above, so it holds either no
# entries or the correct version A entries.
if ! "$PERF" --buildid-dir "$stale_cache" script --ns --no-inline --symfs "$symfs_a" \
	--unwind-style=libunwind -i "$recording" -F tid,time,ip,sym,dso \
	>"$abs_dir/stale-cache.out"; then
	echo "ERROR: perf script failed with the stale build-ID cache" >&2
	status=1
fi
if ! "$PERF" --buildid-dir "$empty_cache" script --ns --no-inline --symfs "$symfs_a" \
	--unwind-style=libunwind -i "$recording" -F tid,time,ip,sym,dso \
	>"$abs_dir/control-cache.out"; then
	echo "ERROR: perf script failed with the control build-ID cache" >&2
	status=1
fi
if ! diff -u "$abs_dir/control-cache.out" "$abs_dir/stale-cache.out"; then
	echo "ERROR: stale build-ID cache changed the replay output" >&2
	status=1
fi

if [ -n "${RUST_LIB:-}" ] && [ -n "${REF_LIB:-}" ]; then
	echo
	echo "=== 4. Rust vs C libunwind on matching --symfs (A) ==="
	./tools/compare_libunwind.py --perf "$PERF" --rust-lib "$RUST_LIB" --ref-lib "$REF_LIB" \
		--symfs "$symfs_a" --no-buildid-cache --with-libdw --scenario c_shlib "$recording" || status=$?
fi

exit "$status"
