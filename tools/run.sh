#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record every program in bin/ with DWARF callchains and compare the
# libunwind and libdw unwinders on the same perf.data.
#
#   PERF=/path/to/perf tools/run.sh [program...]
#
# PERF must be built with both libunwind and libdw support. Set
# LD_LIBRARY_PATH as needed for a libunwind outside the system paths.
# RECORD_PERF (default PERF) records, e.g. to report with a sanitizer build
# of perf only. NORECORD=1 compares the existing data only. DATA (default
# data) is the directory for the perf.data files.
# SCENARIO records and checks one named case in each listed program.
# LOADER=1 starts each program through its PT_INTERP dynamic loader.
# TAG adds a suffix to the recording names, e.g. for another EVENT.
# BRANCHES=1 also records BRANCH_FILTER branch stacks and checks the DWARF
# callers against the recorded calls.

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
ROUNDS=${ROUNDS:-200}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}
DATA=${DATA:-data}
SCENARIO=${SCENARIO:-}
LOADER=${LOADER:-}
TAG=${TAG:-}
BRANCHES=${BRANCHES:-}
BRANCH_FILTER=${BRANCH_FILTER:-any_call,any_ret,u,save_type}
compare_args=()
record_args=()

if [ -n "$SCENARIO" ]; then
	if [ "$#" -eq 0 ]; then
		echo "SCENARIO requires at least one program" >&2
		exit 2
	fi
	for p in "$@"; do
		case $p:$SCENARIO in
			cfi-edge:signal_entry | cfi-edge:reg_ra | \
			cfi-register-swap:reg_swap | cfi-register-stack:reg_swap | \
			namespace-hops:namespace_hops | namespace-hops:namespace_single | \
			ffi-callback:ffi_win64 | ffi-callback:ffi_sysv | \
			cfi-edge-debugframe:signal_entry | cfi-edge-debugframe:reg_ra | \
			cfi-bridge-control:mixed_cfi | cfi-bridge-fp:mixed_cfi | cfi-bridge-frameless:mixed_cfi | \
			fp-stride-limit:mixed_cfi | fp-stride-over:mixed_cfi | fp-stride-control:mixed_cfi | \
			fde-nested:fde_nested | fde-nested-control:fde_nested | \
			fde-overlap:fde_overlap | cfi-edge:fde_boundary | \
			cfi-edge:stack_dump | cfi-edge:stack_dump_short | \
			cpp-*:coroutine_migrate | plugin-lifecycle:plugin_lifecycle | \
			ocaml:ocaml_effect | ocaml:ocaml_callback | \
			c-gcc-O2:c_signal | c-gcc-O2:c_pthread | \
			c-musl-O2:c_signal | c-musl-O2:c_pthread | \
			c-gcc-O2-m32:c_signal | c-gcc-O2-m32:c_pthread | \
			c-clang-O2-m32:c_signal | c-clang-O2-m32:c_pthread | \
			c-gcc-O2-fp-m32:c_signal | c-gcc-O2-fp-m32:c_pthread | \
			go:go_stackgrow | go-noopt:go_stackgrow | go-gccgo:go_stackgrow | \
			go-preempt:go_preempt | \
			pthread-cancel:pthread_cancel | pthread-cancel:pthread_throw | \
			audit-plt:audit_lazy | audit-plt:audit_eager | \
			nofile:nofile_file | nofile:nofile_remap_mremap | nofile:nofile_remap_fixed | \
			nofile:nofile_memfd_dso | nofile:nofile_memfd_exec | nofile:nofile_memfd_exec_newid | \
			skid:skid | \
			fault-entry:fault_ill | fault-entry:fault_segv | fault-entry:fault_trap | \
			pac-aarch64-control:pac_leaf | pac-aarch64-exe:pac_leaf | pac-aarch64-dso:pac_leaf) ;;
			*) echo "Unknown chain check for $p: $SCENARIO" >&2; exit 2 ;;
		esac
	done
	case $SCENARIO in
		namespace_hops | namespace_single) ;; # Checked with the recorded mapping ranges below.
		*) compare_args+=(--scenario "$SCENARIO") ;;
	esac
fi

if [ $# -eq 0 ]; then
	for f in bin/*; do
		[ -f "$f" ] || continue
		case $f in *.so | *.debug | *.dbg | bin/jitmove) ;; *) set -- "$@" "${f#bin/}" ;; esac
	done
fi

interp() {
	readelf -l "bin/$1" 2>/dev/null |
		sed -n 's/.*Requesting program interpreter: \(.*\)]$/\1/p'
}

if [ -n "$LOADER" ]; then
	programs=()
	for p in "$@"; do
		if [ -n "$(interp "$p")" ]; then
			programs+=("$p")
		else
			echo "Skipping $p: no program interpreter" >&2
		fi
	done
	set -- "${programs[@]}"
	if [ "$#" -eq 0 ]; then
		echo "No programs to start through a loader" >&2
		exit 2
	fi
fi
suffix=${SCENARIO:+.$SCENARIO}${LOADER:+.ldso}${BRANCHES:+.branches}${TAG:+.$TAG}
if [ -n "$BRANCHES" ]; then
	record_args+=(-j "$BRANCH_FILTER")
fi

mkdir -p "$DATA"
record_workload() {
	if [ "$p" = namespace-hops ]; then
		"$@" > "$DATA/$name.phases"
	else
		"$@"
	fi
}
for p in "$@"; do
	if [ "$p" = jitmove ]; then
		echo "Use tools/run-jitmove.sh for the JIT relocation workload" >&2
		exit 2
	fi
	[ -n "${NORECORD:-}" ] && break
	workload=("bin/$p")
	case $p in
		namespace-hops)
			workload+=("$PWD/bin/libns-hop.so")
			if [ "$SCENARIO" = namespace_single ]; then workload+=(--single); fi
			;;
		ffi-callback)
			if [ "$SCENARIO" = ffi_sysv ]; then workload+=(sysv both); else workload+=(ms both); fi
			;;
		*) workload+=("$ROUNDS") ;;
	esac
	if [ -n "$LOADER" ]; then
		workload=("$(interp "$p")" "${workload[@]}")
	fi
	event_args=(-e "$EVENT" -F "$FREQ")
	case $p in
		namespace-hops) event_args+=(-k mono) ;;
		ffi-callback) ;;
		go-preempt)
			# Stop at every preemption with execute breakpoints instead of sampling.
			event_args=(-c 1)
			for sym in runtime.asyncPreempt2 runtime.doSigPreempt; do
				addr=$(nm "bin/$p" | awk -v sym="$sym" '$3 == sym { print $1 }')
				if [ -z "$addr" ]; then
					echo "$sym not found in bin/$p" >&2
					exit 1
				fi
				event_args+=(-e "mem:0x$addr:x")
			done
			[ -z "$SCENARIO" ] || workload+=("$SCENARIO")
			;;
		audit-plt)
			audit=(env -u LD_BIND_NOW "LD_AUDIT=$PWD/bin/libaudit-plt.so")
			if [ "$SCENARIO" = audit_eager ]; then
				audit+=(LD_BIND_NOW=1)
			fi
			workload=("${audit[@]}" "${workload[@]}")
			;;
		pthread-cancel)
			[ -z "$SCENARIO" ] || workload+=("${SCENARIO#pthread_}")
			;;
		pac-aarch64-* | plugin-lifecycle | cfi-bridge-* | cfi-register-* | fp-stride-* | \
		fde-overlap | fde-nested | fde-nested-control) ;;
		*)
			[ -z "$SCENARIO" ] || workload+=("$SCENARIO")
			;;
	esac
	err=$(mktemp)
	name=$p$suffix
	if ! record_workload "$RECORD_PERF" record -q "${event_args[@]}" --call-graph "dwarf,$STACK" \
		"${record_args[@]}" -o "$DATA/$name.data" -- "${workload[@]}" 2>"$err"; then
		cat "$err" >&2
		rm -f "$err"
		exit 1
	fi
	rm -f "$err"
done

data=()
for p in "$@"; do
	data+=("$DATA/$p$suffix.data")
done
status=0
./tools/compare.py --perf "$PERF" "${compare_args[@]}" "${data[@]}" || status=$?
case $SCENARIO in
	namespace_hops | namespace_single)
		python3 experiments/mappings/check.py --strict --perf "$PERF" "$DATA/namespace-hops$suffix" || status=$?
		;;
esac
if [ -n "$BRANCHES" ]; then
	echo
	./tools/check_branches.py --perf "$PERF" "${data[@]}" || status=$?
fi
exit "$status"
