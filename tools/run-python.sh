#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record one CPython process and compare the raw and JIT-injected recordings.

set -euo pipefail

cd "$(dirname "$0")/.."
source_dir=$PWD/src/python
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
PYTHON=${PYTHON:-python3}
CC=${CC:-cc}
ROUNDS=${ROUNDS:-1000000000}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}
DATA=${DATA:-data}

python_path=$(command -v -- "$PYTHON") || { echo "Python not found: $PYTHON" >&2; exit 1; }
record_path=$(command -v -- "$RECORD_PERF") || { echo "perf not found: $RECORD_PERF" >&2; exit 1; }
# Keep the Python symlink intact so it can resolve its own environment.
python_path=$(realpath -s -- "$python_path")
record_path=$(realpath -- "$record_path")
python_config=$("$python_path" -E -S - <<'PY'
import sys
import sysconfig

if (sys.implementation.name != "cpython" or sys.version_info < (3, 13)
        or not sysconfig.get_config_var("PY_HAVE_PERF_TRAMPOLINE")):
    sys.exit("Set PYTHON to CPython 3.13 or newer with Linux perf trampoline support")
print(sysconfig.get_path("include"))
print(sysconfig.get_path("platinclude"))
print(sysconfig.get_config_var("EXT_SUFFIX"))
PY
)
mapfile -t config <<< "$python_config"

mkdir -p -- "$DATA"
run_dir=$(mktemp -d -- "$(realpath -- "$DATA")/python.XXXXXX")
echo "CPython recording directory: $run_dir"
# Keep the extension at the addressable path recorded by perf.
"$CC" -O2 -g -fPIC -shared -fno-optimize-sibling-calls \
	-I"${config[0]}" -I"${config[1]}" -o "$run_dir/_pywork${config[2]}" "$source_dir/bridge.c"
cp -- "$source_dir/workload.py" "$run_dir/workload.py"
(
	cd "$run_dir"
	# shellcheck disable=SC2317,SC2329  # Called by the EXIT trap.
	cleanup_marker() {
		local dump marker
		for dump in "$PWD"/jit-*.dump; do
			[[ -f $dump ]] || continue
			marker=/tmp/${dump##*/}
			if [[ -L $marker && $(readlink -- "$marker") == "$dump" ]]; then
				unlink -- "$marker"
			fi
		done
	}
	trap cleanup_marker EXIT
	# CPython opens /tmp/jit-<pid>.dump and timestamps it with CLOCK_MONOTONIC.
	# The symlink puts the mapped file and perf's generated ELFs in this directory.
	# shellcheck disable=SC2016  # The recorded shell supplies the PID and PWD.
	"$record_path" record -q --clockid mono -e "$EVENT" -F "$FREQ" \
		--call-graph "dwarf,$STACK" -o python.raw.data -- bash -eu -c '
			dump=$PWD/jit-$$.dump
			: > "$dump"
			ln -sT -- "$dump" "/tmp/${dump##*/}"
			exec "$1" -E -S -X perf_jit "$PWD/workload.py" "$2"
		' bash "$python_path" "$ROUNDS"
	dumps=(jit-*.dump)
	if [[ ! -s ${dumps[0]} ]]; then
		echo "CPython did not write a JIT dump" >&2
		exit 1
	fi
	"$record_path" inject --jit -i python.raw.data -o python.jit.data
	jitted=(jitted-*.so)
	if [[ ! -s ${jitted[0]} ]]; then
		echo "perf inject did not generate JIT ELF files" >&2
		exit 1
	fi
)
./tools/compare.py --perf "$PERF" --python --examples 0 --patterns 3 \
	"$run_dir/python.raw.data" "$run_dir/python.jit.data"
