#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Compare one runtime's raw and jitdump-injected call chains.
set -euo pipefail

cd "$(dirname "$0")/.."
root=$PWD
export DEBUGINFOD_URLS=
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
DATA=${DATA:-data}
ROUNDS=${ROUNDS-1000}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}

check=0
if [[ ${1:-} == --check ]]; then
	check=1
	ROUNDS=3
	shift
fi
if [[ $# != 1 || ! $1 =~ ^(wasmtime|dotnet|julia|erlang)$ ]]; then
	echo "Usage: $0 [--check] wasmtime|dotnet|julia|erlang" >&2
	exit 2
fi
runtime=$1
if ! [[ $ROUNDS =~ ^[1-9][0-9]{0,9}$ ]] || (( ROUNDS > 2147483647 )); then
	echo "ROUNDS must be a positive integer up to 2147483647" >&2
	exit 2
fi

if (( check )); then
	run_dir=$(mktemp -d)
	trap 'rm -rf -- "$run_dir"' EXIT
else
	record_path=$(command -v -- "$RECORD_PERF") || { echo "perf not found: $RECORD_PERF" >&2; exit 1; }
	record_path=$(realpath -- "$record_path")
	mkdir -p -- "$DATA"
	run_dir=$(mktemp -d -- "$(realpath -- "$DATA")/$runtime.XXXXXX")
	echo "$runtime recording directory: $run_dir"
fi
(
	cd "$run_dir"
	case $runtime in
		wasmtime)
			cmd=(wasmtime run -C inlining=n --profile=jitdump --invoke run
				"$root/src/wasmtime/workload.wat" "$ROUNDS")
			;;
		julia)
			cmd=(env OPENBLAS_NUM_THREADS=1 ENABLE_JITPROFILING=1 "JITDUMPDIR=$PWD" julia --startup-file=no
				-t1 "$root/src/julia/workload.jl" "$ROUNDS")
			;;
		dotnet)
			export DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
			dotnet build "$root/src/dotnet/Workload.csproj" -c Release --artifacts-path "$PWD" -o "$PWD/out"
			cmd=(env DOTNET_PerfMapEnabled=2 DOTNET_TieredCompilation=0
				dotnet out/Workload.dll "$ROUNDS")
			;;
		erlang)
			erlc "$root/src/erlang/perf_workload.erl"
			cmd=(erl +S 1 +JPperf dump +JPperf fp -noshell -s perf_workload main
				-s erlang halt -extra "$ROUNDS")
			;;
	esac
	if [[ $runtime == dotnet || $runtime == erlang ]]; then
		# Both runtimes open /tmp/jit-<pid>.dump. Keep the mapped file and
		# perf inject's generated ELFs in the recording directory.
		# shellcheck disable=SC2329  # Called by the EXIT trap.
		cleanup_marker() {
			local dump marker
			for dump in "$PWD"/jit-*.dump; do
				marker=/tmp/${dump##*/}
				if [[ -L $marker && $(readlink -- "$marker") == "$dump" ]]; then
					unlink -- "$marker"
				fi
			done
		}
		trap cleanup_marker EXIT
		# shellcheck disable=SC2016  # Use the PID of the recorded process.
		cmd=(bash -eu -c '
			dump=$PWD/jit-$$.dump
			: > "$dump"
			ln -sT -- "$dump" "/tmp/${dump##*/}"
			exec "$@"
		' bash "${cmd[@]}")
	fi
	if (( check )); then
		result=$("${cmd[@]}")
		if [[ $result != 4173017363 ]]; then
			echo "$runtime: unexpected checksum: $result" >&2
			exit 1
		fi
	else
		"$record_path" record -q --clockid mono -e "$EVENT" -F "$FREQ" \
			--call-graph "dwarf,$STACK" -o "$runtime.raw.data" -- "${cmd[@]}"
	fi
	shopt -s nullglob
	dumps=(jit-*.dump .debug/jit/*/jit-*.dump)
	if (( ${#dumps[@]} != 1 )) || [[ ! -s ${dumps[0]} ]]; then
		echo "$runtime: expected one nonempty jitdump" >&2
		exit 1
	fi
	python3 "$root/tools/check_jitdump.py" "$runtime" "${dumps[0]}"
	if (( !check )); then
		"$record_path" inject --jit -i "$runtime.raw.data" -o "$runtime.jit.data"
	fi
)
if (( check )); then exit 0; fi
./tools/compare.py --perf "$PERF" --jit-runtime "$runtime" --no-inline --examples 0 --patterns 3 \
	"$run_dir/$runtime.raw.data" "$run_dir/$runtime.jit.data"
