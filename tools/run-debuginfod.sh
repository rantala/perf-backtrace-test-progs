#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Build a stripped C executable + shared library whose workload unwind info
# lives only in separate .debug_frame files (no workload .eh_frame, no
# .debug_frame, no .gnu_debuglink in the runtime binaries), serve those .debug
# files from a local debuginfod server (elfutils debuginfod -F if installed,
# otherwise tools/debuginfod_server.py), and verify unwinding fails without
# --debuginfod and succeeds with --debuginfod.

set -euo pipefail

cd "$(dirname "$0")/.."

PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
CC=${CC:-gcc}
OBJCOPY=${OBJCOPY:-objcopy}
DATA=${DATA:-data}
EVENT=${EVENT:-cycles:u}
FREQ=${FREQ:-997}
STACK=${STACK:-8192}
ROUNDS=${ROUNDS:-25}
DEBUGINFOD_SERVER=${DEBUGINFOD_SERVER:-auto}

case "$DEBUGINFOD_SERVER" in
	auto | debuginfod | python) ;;
	*) echo "Invalid DEBUGINFOD_SERVER=$DEBUGINFOD_SERVER (expected auto, debuginfod, or python)" >&2; exit 2 ;;
esac
if [ "$DEBUGINFOD_SERVER" = debuginfod ] && ! command -v debuginfod >/dev/null 2>&1; then
	echo "DEBUGINFOD_SERVER=debuginfod requested, but debuginfod is not installed" >&2
	exit 1
fi

if ! "$RECORD_PERF" version --build-options 2>/dev/null | grep -q 'debuginfod:.*\[ on'; then
	echo "$RECORD_PERF was not built with libdebuginfod support (set RECORD_PERF to a perf with debuginfod enabled)" >&2
	exit 1
fi

mkdir -p "$DATA"
dir=$(mktemp -d "$DATA/debuginfod.XXXXXX")
srv_pid=""
stop_server() {
	local pid=$1
	[ -n "$pid" ] || return 0
	kill "$pid" 2>/dev/null || return 0
	for _ in $(seq 1 20); do
		if ! kill -0 "$pid" 2>/dev/null; then
			wait "$pid" 2>/dev/null || true
			return 0
		fi
		sleep 0.1
	done
	kill -9 "$pid" 2>/dev/null || true
	wait "$pid" 2>/dev/null || true
}
cleanup() {
	stop_server "$srv_pid"
	srv_pid=""
}
trap cleanup EXIT

mkdir -p "$dir/bin" "$dir/srv" "$dir/cache" "$dir/bid-off" "$dir/bid-on"

nocfi=(-fno-asynchronous-unwind-tables -fno-unwind-tables -fomit-frame-pointer)
"$CC" -O2 -g "${nocfi[@]}" -fPIC -shared -Wl,--build-id=sha1 \
	-Wl,-soname,libwork-debuginfod.so -o "$dir/bin/libwork-debuginfod.so" src/c/libwork.c
"$CC" -O2 -g "${nocfi[@]}" -Wl,--build-id=sha1 \
	-o "$dir/bin/c-debuginfod" src/c/workload.c \
	-L"$dir/bin" -l:libwork-debuginfod.so "-Wl,-rpath,\$ORIGIN" -lm -pthread

# Verify workload functions have no runtime .eh_frame FDEs before stripping symbols.
python3 - "$dir/bin/c-debuginfod" "$dir/bin/libwork-debuginfod.so" <<'PY'
import re, subprocess, sys
targets = {
    "c-debuginfod": ("spin", "shlib_cb", "scenario_shlib", "main"),
    "libwork-debuginfod.so": ("lib_inner", "lib_outer"),
}
for path in sys.argv[1:]:
    name = path.rsplit("/", 1)[-1]
    syms = subprocess.check_output(["nm", "-S", "--defined-only", path], text=True)
    ranges = {
        sym: (int(a, 16), int(a, 16) + int(sz, 16))
        for a, sz, sym in re.findall(r"^(\w+) (\w+) [tT] (\S+)$", syms, re.M)
    }
    eh = subprocess.check_output(["readelf", "--debug-dump=frames", path], text=True)
    eh_only = eh.partition("Contents of the .debug_frame section:")[0]
    fdes = [(int(lo, 16), int(hi, 16)) for lo, hi in re.findall(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", eh_only)]
    for sym in targets[name]:
        lo, hi = ranges[sym]
        if any(a < hi and lo < b for a, b in fdes):
            sys.exit(f"{path}: unexpected .eh_frame FDE covering workload function {sym}")
PY

bids=()
for f in "$dir/bin/c-debuginfod" "$dir/bin/libwork-debuginfod.so"; do
	base=$(basename "$f")
	bid=$(readelf -n "$f" | awk '/Build ID:/{print $3; exit}')
	if [ -z "$bid" ]; then
		echo "$f: missing GNU Build ID" >&2
		exit 1
	fi
	bids+=("$bid")
	"$OBJCOPY" --only-keep-debug "$f" "$dir/srv/$base.debug"
	"$OBJCOPY" --strip-all "$f"
	if readelf -WS "$f" | grep -qE '\.(debug_frame|gnu_debuglink)\b'; then
		echo "$f: unexpected .debug_frame or .gnu_debuglink left in runtime binary" >&2
		exit 1
	fi
done

wait_for_bids() {
	local base_url=$1
	python3 - "$base_url" "${bids[@]}" <<'PY'
import sys, time, urllib.error, urllib.request
base = sys.argv[1]
bids = sys.argv[2:]
deadline = time.monotonic() + 15.0
while time.monotonic() < deadline:
    ok = True
    for bid in bids:
        try:
            with urllib.request.urlopen(f"{base}/buildid/{bid}/debuginfo", timeout=1.0) as r:
                if r.status != 200 or not r.read(4):
                    ok = False
                    break
        except (OSError, urllib.error.URLError):
            ok = False
            break
    if ok:
        sys.exit(0)
    time.sleep(0.1)
sys.exit(f"debuginfod at {base} did not index all fixture build IDs in time")
PY
}

start_server() {
	local use_native=0
	local listen_args=()
	if [ "$DEBUGINFOD_SERVER" = debuginfod ]; then
		use_native=1
		if debuginfod --help 2>&1 | grep -q -- '--listen-address'; then
			listen_args=(--listen-address=127.0.0.1)
		fi
	elif [ "$DEBUGINFOD_SERVER" = auto ] && command -v debuginfod >/dev/null 2>&1; then
		if debuginfod --help 2>&1 | grep -q -- '--listen-address'; then
			use_native=1
			listen_args=(--listen-address=127.0.0.1)
		fi
	fi

	if (( use_native )); then
		for _ in 1 2 3 4 5; do
			port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()')
			env DEBUGINFOD_URLS="" debuginfod -F "${listen_args[@]}" -p "$port" \
				-d "$dir/debuginfod.sqlite" "$dir/srv" >"$dir/server.log" 2>&1 &
			srv_pid=$!
			if wait_for_bids "http://127.0.0.1:$port" 2>/dev/null; then
				echo "debuginfod server: debuginfod -F on 127.0.0.1:$port"
				return 0
			fi
			stop_server "$srv_pid"
			srv_pid=""
		done
		echo "debuginfod -F did not index fixture build IDs; see $dir/server.log" >&2
		exit 1
	fi

	python3 tools/debuginfod_server.py --port 0 --port-file "$dir/port" \
		--log-file "$dir/server.log" "$dir/srv" &
	srv_pid=$!
	for _ in $(seq 1 50); do
		[ -s "$dir/port" ] && break
		sleep 0.05
	done
	port=$(cat "$dir/port" 2>/dev/null || true)
	if [ -z "$port" ]; then
		echo "tools/debuginfod_server.py failed to start; see $dir/server.log" >&2
		exit 1
	fi
	wait_for_bids "http://127.0.0.1:$port"
	echo "debuginfod server: tools/debuginfod_server.py on 127.0.0.1:$port"
}

start_server
url="http://127.0.0.1:$port"

echo "Recording directory: $dir"

# 1. Control: record without debuginfod (explicit empty URLs and /dev/null perfconfig).
env DEBUGINFOD_URLS="" PERF_CONFIG=/dev/null \
	"$RECORD_PERF" --buildid-dir "$dir/bid-off" record -q --buildid-all \
	-e "$EVENT" -F "$FREQ" --call-graph "dwarf,$STACK" \
	-o "$dir/off.data" -- "$dir/bin/c-debuginfod" "$ROUNDS" c_shlib

# 2. Test: record with --debuginfod so perf fetches both .debug files over HTTP.
env DEBUGINFOD_URLS="" DEBUGINFOD_CACHE_PATH="$dir/cache" PERF_CONFIG=/dev/null \
	"$RECORD_PERF" --buildid-dir "$dir/bid-on" record -q --buildid-all \
	--debuginfod="$url" \
	-e "$EVENT" -F "$FREQ" --call-graph "dwarf,$STACK" \
	-o "$dir/on.data" -- "$dir/bin/c-debuginfod" "$ROUNDS" c_shlib

echo
echo "=== Replay without debuginfod (explicit libdw) ==="
libdw_cfg="$dir/libdw.perfconfig"
printf '[unwind]\n\tstyle = libdw\n' > "$libdw_cfg"
off_raw=$(env DEBUGINFOD_URLS="" PERF_CONFIG="$libdw_cfg" \
	"$PERF" --buildid-dir "$dir/bid-off" script -i "$dir/off.data" --no-inline -F ip,sym,dso)
off_workload_hits=$(awk '/\((.*\/)?(c-debuginfod|libwork-debuginfod\.so)\)$/{n++} END{print n+0}' <<<"$off_raw")
if [ "$off_workload_hits" -eq 0 ]; then
	echo "control recording had no samples mapped in c-debuginfod or libwork-debuginfod.so" >&2
	exit 1
fi
off_chains=$(awk '/^$/{if(s)print s;s="";next} /^\t/{s=(s?s" < ":"")$2}' <<<"$off_raw")
printf '%s\n' "$off_chains" | sort | uniq -c | sort -rn | awk 'NR <= 5'
echo "control workload-mapped frames: $off_workload_hits"
if grep -qE '\b(shlib_cb|lib_inner|lib_outer|scenario_shlib)\b' <<<"$off_chains"; then
	echo "control replay unexpectedly recovered stripped workload callers without debuginfod" >&2
	exit 1
fi

echo
echo "=== Replay with debuginfod (--buildid-dir $dir/bid-on) ==="
rc=0
out=$(env DEBUGINFOD_URLS="" tools/compare.py --perf "$PERF" --buildid-dir "$dir/bid-on" \
	--scenario c_shlib "$dir/on.data" 2>&1) || rc=$?
printf '%s\n' "$out"
if [ "$rc" -ne 0 ]; then
	# libunwind usually stops without .eh_frame unless built with
	# -Ddebug_frame=enabled. Accept that only if libdw recovers every
	# c_shlib chain via debuginfod and libunwind replays without error,
	# stopping early on the expected chain instead of naming a wrong caller.
	if ! grep -qE 'on libdw: ([1-9][0-9]*)/\1 chains matched' <<<"$out" ||
		! python3 - "$PERF" "$dir/bid-on" "$dir/on.data" <<'PY'
import sys

sys.path.insert(0, "tools")
from compare import SCENARIOS, perf_script

perf, buildid_dir, data = sys.argv[1:]
expected = SCENARIOS["c_shlib"]
try:
    sampled, _ = perf_script(perf, data, buildid_dir=buildid_dir)
    samples, _ = perf_script(perf, data, "libunwind", buildid_dir=buildid_dir)
except RuntimeError as err:
    sys.exit(str(err))
keys = [key for key, chain in sampled.items() if chain and chain[0][0] == expected[0]]
if not keys:
    sys.exit(f"no samples in {expected[0]}")
for key in keys:
    names = tuple(frame[0] for frame in samples.get(key, ()))
    n = min(len(names), len(expected))
    if not names or names[:n] != expected[:n]:
        sys.exit(f"libunwind: {' < '.join(names) or '<empty>'} leaves the c_shlib chain")
print(f"libunwind stays on the c_shlib chain in all {len(keys)} sample(s)")
PY
	then
		exit "$rc"
	fi
fi

if [ -x bin/dwfl-sources ]; then
	echo
	echo "=== Direct libdwfl (bin/dwfl-sources) with DEBUGINFOD_URLS ==="
	dwfl_out=$(DEBUGINFOD_URLS="$url" DEBUGINFOD_CACHE_PATH="$dir/cache-dwfl" \
		bin/dwfl-sources --delay-ms 30 -- "$dir/bin/c-debuginfod" 50 c_shlib)
	printf '%s\n' "$dwfl_out"
	if ! grep -q 'lib_outer.*\[dwarf\]' <<<"$dwfl_out"; then
		echo "bin/dwfl-sources did not unwind lib_outer from debuginfod [dwarf]" >&2
		exit 1
	fi
fi
