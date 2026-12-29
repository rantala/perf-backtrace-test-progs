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
scale_rounds=${ROUNDS-1}
ROUNDS=${ROUNDS:-200}
FREQ=${FREQ:-997}
SCENARIO=${SCENARIO:-}
if [ "$SCENARIO" = stack_dump_short ]; then
	# The leaf's return address is at bytes 4088-4095 of the stack, just
	# past a 4088-byte dump.
	STACK=${STACK:-4088}
	if [ "$STACK" != 4088 ]; then
		echo "SCENARIO=stack_dump_short requires STACK=4088" >&2
		exit 2
	fi
elif [ "$SCENARIO" = proepi ] || [ "$SCENARIO" = lazy_plt ]; then
	# All hits can arrive in one burst. These shallow chains fit in 4 KiB.
	STACK=${STACK:-4096}
fi
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}
DATA=${DATA:-data}
LOADER=${LOADER:-}
TAG=${TAG:-}
BRANCHES=${BRANCHES:-}
BRANCH_FILTER=${BRANCH_FILTER:-any_call,any_ret,u,save_type}
compare_args=()
record_args=()
dwp_cache=""
trap '[ -z "$dwp_cache" ] || rm -rf -- "$dwp_cache"' EXIT

if [ -n "$SCENARIO" ]; then
	if [ "$#" -eq 0 ]; then
		echo "SCENARIO requires at least one program" >&2
		exit 2
	fi
	for p in "$@"; do
		case $p:$SCENARIO in
			cfi-edge:signal_entry | cfi-edge:reg_ra | \
			edge-riscv64:nocfi_fp | edge-riscv64:vec_epilogue | \
			edge-riscv64:c_jalr | edge-riscv64:save_restore | \
			edge-riscv64:millicode | edge-riscv64:vlenb | \
			edge-riscv64-zcmp:zcmp | edge-riscv64-zcmp-wide:zcmp_wide | \
			edge-riscv64-zcmt:zcmt | edge-riscv32-cjal:c_jal | \
			edge-riscv64-zicfiss:zicfiss | \
			edge-s390x:s390_backchain | edge-loongarch64:la_frame | \
			edge-s390x-frames:s390_sigreturn | edge-s390x-frames:s390_packed | \
			edge-ppc64le:ppc_local | \
			edge-aarch64-sme:sme_vg | edge-ppc64le-savegpr:ppc_savegpr | \
			edge-armhf-ehabi:ehabi_vsave | edge-armhf-ehabi:ehabi_fstmfdx | \
			edge-armhf-ehabi:ehabi_setfp | edge-armhf-ehabi:ehabi_bigpad | \
			edge-armhf-ehabi:ehabi_long | edge-armhf-ehabi:ehabi_generic | \
			outermost:outermost | rseq-abort:rseq_abort | tlsdesc:tlsdesc | \
			cfi-jump:cfi_jump | \
			cfi-edge:val_offset | cfi-edge:deref_size | \
			cfi-edge:def_cfa_after_expr | cfi-edge:deep_state | \
			cfi-expr-edge:expr_bra | cfi-expr-edge:expr_addr | \
			cfi-expr-edge:cfa_exotic | \
			cfi-expr-edge-split:expr_bra | cfi-expr-edge-split:expr_addr | \
			cfi-expr-edge-split:cfa_exotic | \
			cfi-encoding-edge:restore | cfi-encoding-edge:loop_ok | \
			cfi-encoding-edge:skip_end | cfi-encoding-edge:steps_over | \
			cfi-encoding-edge:stack_mid | cfi-encoding-edge:stack_over | \
			cfi-encoding-edge:eh_aug | cfi-encoding-edge:zpr_uleb | \
			cfi-encoding-edge:sdata2 | cfi-encoding-edge:aligned | \
			cfi-encoding-edge:expr_mod | cfi-encoding-edge:div_zero | \
			cfi-encoding-edge:mod_zero | cfi-encoding-edge:code_align | \
			cfi-encoding-edge:ra_column | cfi-encoding-edge:data_align | \
			cfi-encoding-edge:cie_v3 | cfi-encoding-edge:extended | \
			cfi-encoding-edge:unaligned_cfa | \
			cfi-pcrel-sleb:pcrel_sleb | cfi-pcrel-sleb:pcrel_sdata4 | \
			apx-edge:apx_ra | apx-edge:apx_cfa | \
			shstk-edge:shstk_control | shstk-edge:shstk_ra | shstk-edge:shstk_signal | \
			cfi-reg-expr:expr_rip | cfi-reg-expr:val_expr_rip | \
			cfi-reg-expr:val_expr_reg | cfi-reg-expr:val_expr_reg_opreg | \
			cfi-reg-expr:reg_chain | \
			noreturn-end:noreturn_end | \
			cfi-register-swap:reg_swap | cfi-register-stack:reg_swap | \
			namespace-hops:namespace_hops | namespace-hops:namespace_single | \
			ffi-callback:ffi_win64 | ffi-callback:ffi_sysv | \
			cfi-edge-debugframe:signal_entry | cfi-edge-debugframe:reg_ra | \
			cfi-edge-debugframe:val_offset | cfi-edge-debugframe:deref_size | \
			cfi-edge-debugframe:def_cfa_after_expr | cfi-edge-debugframe:deep_state | \
			cfi-setloc-debugframe:setloc_debugframe | cfi-sized-aug:sized_aug | \
			fallback-edge:sa_restorer | fallback-edge:proepi | \
			fallback-edge:lazy_plt | fallback-edge:vsyscall | \
			cfi-bridge-control:mixed_cfi | cfi-bridge-fp:mixed_cfi | cfi-bridge-frameless:mixed_cfi | \
			cfi-debug-bridge-eh:mixed_cfi | cfi-debug-bridge-both:mixed_cfi | \
			cfi-debug-bridge-hole:mixed_cfi | cfi-debug-bridge-side:mixed_cfi | \
			cfi-realign:realign_regs | cfi-realign-control:realign_regs | \
			fp-chain:fp_chain | fp-chain-control:fp_chain | \
			fp-stride-limit:mixed_cfi | fp-stride-over:mixed_cfi | fp-stride-control:mixed_cfi | \
			fp-altstack:fp_altstack | fp-altstack-control:fp_altstack | \
			fde-nested:fde_nested | fde-nested-control:fde_nested | \
			fde-nested:fde_nested_tail | fde-nested-control:fde_nested_tail | \
			fde-nested-nohdr-inner:fde_nested | fde-nested-nohdr-inner:fde_nested_tail | \
			fde-nested-nohdr-outer:fde_nested | fde-nested-nohdr-outer:fde_nested_tail | \
			fde-overlap:fde_overlap | fde-zero-range:mixed_cfi | \
			eh-split-phdr-control:mixed_cfi | eh-split-phdr-sstrip:mixed_cfi | \
			eh-omit-table:mixed_cfi | cfi-dwarf64:mixed_cfi | cfi-edge:fde_boundary | \
			eh-hdr-control:mixed_cfi | eh-hdr-unsorted:mixed_cfi | \
			eh-hdr-short:mixed_cfi | eh-hdr-long:mixed_cfi | \
			eh-hdr-version:mixed_cfi | eh-hdr-pcrel:mixed_cfi | eh-hdr-datarel:mixed_cfi | \
			eh-hdr-tombstone:mixed_cfi | eh-tombstone-control:mixed_cfi | \
			eh-tombstone-far:mixed_cfi | eh-mold-empty-fde:mixed_cfi | \
			alias-zero:alias_binding | alias-sized:alias_binding | \
			frame-lld-near:frame_lld | frame-lld-id32:frame_lld | frame-lld-wide:frame_lld | frame-lld-far:frame_lld | \
			cfi-edge:stack_dump | cfi-edge:stack_dump_short | \
			exec-replace-before:exec_after | exec-replace-nohdr-before:exec_after | \
			second-rx-segment:second_rx | second-rx-control:second_rx | \
			noncontig-dso:noncontig_dso | dso-reuse:dso_reuse | \
			sig-nested:sig_nested | sig-nested:swapcontext | \
			sig-nested:siglongjmp | sig-nested:siglongjmp_same | \
			libgcc-unwind:unwind_backtrace | libgcc-unwind:unwind_search | \
			dynamic-corner:jit_fp | dynamic-corner:jit_nofp | \
			dynamic-corner:newline_dso | dynamic-corner:plain_dso | cache-stress:cache_stress | \
			cpp-*:coroutine_migrate | inlines-cpp:cpp_inlines | \
			dwp-mixed:dwp_mixed | dwp-mixed-loose:dwp_mixed | plugin-lifecycle:plugin_lifecycle | \
			compact-mold-control:compact_debug | compact-mold-compact:compact_debug | \
			compact-mold-split:compact_debug | compact-mold-compact-split:compact_debug | \
			haskell:ghc_stack | swift-async:swift_async | \
			ocaml:ocaml_effect | ocaml:ocaml_callback | \
			c-gcc-O2:c_signal | c-gcc-O2:c_pthread | c-gcc-O2:c_pthreads | c-gcc-O2:c_shlib | \
			c-gcc-O2-xonly-mold:c_signal | c-gcc-O2-xonly-mold:c_pthread | \
			c-gcc-O2-xonly-mold:c_pthreads | c-gcc-O2-xonly-mold:c_shlib | \
			c-gcc-O2-fp:c_shlib | c-clang-O2-fp:c_shlib | \
			c-gcc-O2-align8-buildid:c_shlib | c-gcc-O2-base-exe:c_shlib | c-gcc-O2-base-dso:c_shlib | \
			c-gcc-O2-lld:c_shlib | \
			c-musl-O2:c_signal | c-musl-O2:c_pthread | c-musl-O2:c_pthreads | c-musl-O2:c_shlib | \
			c-*-m32:c_signal | c-*-m32:c_pthread | c-*-m32:c_pthreads | c-*-m32:c_shlib | \
			c-aarch64-*:c_signal | c-aarch64-*:c_pthread | c-aarch64-*:c_pthreads | c-aarch64-*:c_shlib | \
			c-riscv64-*:c_signal | c-riscv64-*:c_pthread | c-riscv64-*:c_pthreads | c-riscv64-*:c_shlib | \
			c-armhf-*:c_signal | c-armhf-*:c_pthread | c-armhf-*:c_pthreads | c-armhf-*:c_shlib | \
			c-s390x-*:c_signal | c-s390x-*:c_pthread | c-s390x-*:c_pthreads | c-s390x-*:c_shlib | \
			c-loongarch64-*:c_signal | c-loongarch64-*:c_pthread | c-loongarch64-*:c_pthreads | c-loongarch64-*:c_shlib | \
			c-ppc64le-*:c_signal | c-ppc64le-*:c_pthread | c-ppc64le-*:c_pthreads | c-ppc64le-*:c_shlib | \
			edge-m32:ebp_zero_outer | edge-m32:x86_sa_restorer | edge-m32:x86_sa_restorer_adj | \
			datarel-m32:datarel | datarel-m32:pcrel | \
			edge-m32:pc_thunk | edge-m32:pc_thunk_nocfi | edge-m32:vdso_syscall | \
			go:go_stackgrow | go-noopt:go_stackgrow | go-gccgo:go_stackgrow | \
			go-preempt:go_preempt | \
			pthread-cancel:pthread_cancel | pthread-cancel:pthread_throw | \
			audit-plt:audit_lazy | audit-plt:audit_eager | \
			ifunc-lazy:ifunc_lazy | ifunc-lazy:ifunc_eager | \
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

# Print the ELF machine number of a file, or nothing if it is not ELF.
elf_machine() {
	[ "$(head -c 4 -- "$1" | od -An -tx1 | tr -d ' \n')" = 7f454c46 ] || return 0
	od -An -tu2 -j 18 -N 2 -- "$1" | tr -d ' \n'
}

if [ $# -eq 0 ]; then
	# Programs for other architectures need a perf on their own hardware.
	host_machine=$(elf_machine "$BASH")
	foreign=0
	for f in bin/*; do
		[ -f "$f" ] || continue
		case $f in
			*.so | *.debug | *.dbg | *.dwp | bin/c-gcc-O2-static-upx | bin/jitmove | bin/same-address-* | bin/exec-self | bin/clone-after | bin/edge-riscv64-zcmp | \
			bin/edge-riscv64-zcmp-wide | bin/edge-riscv64-zcmt | bin/edge-riscv32-cjal | \
			bin/edge-riscv64-zicfiss | \
			bin/edge-s390x | bin/edge-s390x-frames | bin/edge-loongarch64 | bin/edge-ppc64le | bin/edge-ppc64le-* | \
			bin/apx-edge | bin/shstk-edge | bin/uprobe-workload | bin/uprobe-workload-* | bin/edge-armhf-* | bin/edge-x32 | bin/edge-aarch64-* | bin/scale-* | \
			bin/dwfl-sources | bin/dwflst-sample) ;;
			*)
				machine=$(elf_machine "$f")
				# EM_X86_64 (62) hosts also run EM_386 (3) programs.
				if [ -z "$machine" ] || [ "$machine" = "$host_machine" ] ||
					{ [ "$host_machine" = 62 ] && [ "$machine" = 3 ]; }; then
					set -- "$@" "${f#bin/}"
				else
					foreign=$((foreign + 1))
				fi
				;;
		esac
	done
	if [ "$foreign" -gt 0 ]; then
		echo "Skipping $foreign program(s) built for another architecture" >&2
	fi
	if [ "$#" -eq 0 ]; then
		echo "No eligible programs found in bin/" >&2
		exit 2
	fi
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
for p in "$@"; do
	if [ "$p" = eh-split-phdr-sstrip ]; then
		symmap=build/frame/eh-split-phdr-sstrip.syms.json
		if [ ! -f "$symmap" ]; then
			echo "Missing $symmap; build with make bin/eh-split-phdr-sstrip" >&2
			exit 2
		fi
		compare_args+=(--symbol-map "$symmap")
		break
	fi
done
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
		scale-*)
			if ! [[ $scale_rounds =~ ^[1-9][0-9]{0,9}$ ]] || (( scale_rounds > 2147483647 )); then
				echo "ROUNDS must be a positive integer up to 2147483647" >&2
				exit 2
			fi
			workload+=("$scale_rounds")
			;;
		namespace-hops)
			workload+=("$PWD/bin/libns-hop.so")
			if [ "$SCENARIO" = namespace_single ]; then workload+=(--single); fi
			;;
		ffi-callback)
			if [ "$SCENARIO" = ffi_sysv ]; then workload+=(sysv both); else workload+=(ms both); fi
			;;
		exec-replace-before)
			workload+=("$ROUNDS" "$PWD/bin/exec-replace-after")
			;;
		exec-replace-nohdr-before)
			workload+=("$ROUNDS" "$PWD/bin/exec-replace-nohdr-after")
			;;
		second-rx-segment | second-rx-control | alias-* | frame-lld-* | edge-riscv64-zcmp | \
		edge-riscv64-zcmp-wide | edge-riscv64-zcmt | edge-riscv32-cjal | edge-riscv64-zicfiss | \
		edge-s390x | edge-s390x-frames | edge-loongarch64 | edge-ppc64le | edge-ppc64le-savegpr | \
		edge-aarch64-sme) ;;
		*) workload+=("$ROUNDS") ;;
	esac
	loader=()
	if [ -n "$LOADER" ]; then
		loader=("$(interp "$p")")
	fi
	workload=("${loader[@]}" "${workload[@]}")
	event_args=(-e "$EVENT" -F "$FREQ")
	prog_record_args=()
	case $p in
		dwp-mixed | dwp-mixed-loose | compact-mold-*) prog_record_args+=(--no-buildid-cache) ;;
	esac
	case $p in
		namespace-hops) event_args+=(-k mono) ;;
		ffi-callback) ;;
		dynamic-corner)
			case $SCENARIO in
				newline_dso | plain_dso)
					# Keep the plugin at the path recorded in the mmap events.
					plugin_dir=$(mktemp -d -- "$(realpath -- "$DATA")/$p$suffix.XXXXXX")
					workload+=("$SCENARIO" "$plugin_dir")
					;;
				"") ;;
				*) workload+=("$SCENARIO") ;;
			esac
			;;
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
		ifunc-lazy)
			workload=(env -u LD_BIND_NOW "${workload[@]}")
			[ -z "$SCENARIO" ] || workload+=("$SCENARIO")
			;;
		shstk-edge)
			workload=(env GLIBC_TUNABLES=glibc.cpu.x86_shstk=on "${workload[@]}")
			[ -z "$SCENARIO" ] || workload+=("$SCENARIO")
			;;
		fallback-edge)
			case $SCENARIO in
				proepi)
					event_args=(-c 1)
					for sym in nocfi_pro_mid nocfi_epi_add nocfi_epi_pop; do
						addr=$(nm "bin/$p" | awk -v sym="$sym" '$3 == sym { print $1 }')
						if [ -z "$addr" ]; then
							echo "$sym not found in bin/$p" >&2
							exit 1
						fi
						event_args+=(-e "mem:0x$addr:x")
					done
					workload=("${loader[@]}" "bin/$p" 8 proepi)
					;;
				lazy_plt)
					addr=$(nm "bin/$p" | awk '$3 == "nocfi_lazy_plt_stub" { print $1 }')
					if [ -z "$addr" ]; then
						echo "nocfi_lazy_plt_stub not found in bin/$p" >&2
						exit 1
					fi
					event_args=(-c 1 -e "mem:0x$addr:x")
					workload=("${loader[@]}" "bin/$p" 8 lazy_plt)
					;;
				vsyscall)
					event_args=(-c 10 -e page-faults)
					workload=("${loader[@]}" "bin/$p" 5 vsyscall)
					;;
				*)
					[ -z "$SCENARIO" ] || workload+=("$SCENARIO")
					;;
			esac
			;;
		fde-nested | fde-nested-control | fde-nested-nohdr-inner | fde-nested-nohdr-outer)
			[ "$SCENARIO" = fde_nested_tail ] && workload+=("$SCENARIO")
			;;
		edge-riscv64-zcmp | edge-riscv64-zcmp-wide | edge-riscv64-zcmt | edge-riscv64-zicfiss | \
		edge-riscv32-cjal | edge-s390x | edge-s390x-frames | edge-loongarch64 | edge-ppc64le | \
		edge-ppc64le-savegpr | edge-aarch64-sme | \
		haskell | swift-async | pac-aarch64-* | plugin-lifecycle | cfi-bridge-* | cfi-debug-bridge-* | \
		cfi-register-* | cfi-realign | cfi-realign-control | fp-chain | fp-chain-control | fp-stride-* | fp-altstack | fp-altstack-control | \
		fde-overlap | fde-zero-range | \
		eh-split-phdr-* | eh-omit-table | eh-hdr-* | eh-tombstone-* | eh-mold-empty-fde | alias-* | frame-lld-* | cfi-dwarf64 | noreturn-end | inlines-cpp | dwp-mixed | dwp-mixed-loose | compact-mold-* | \
		cfi-setloc-debugframe | cfi-sized-aug | exec-replace-* | second-rx-* | noncontig-dso | dso-reuse | cache-stress) ;;
		*)
			[ -z "$SCENARIO" ] || workload+=("$SCENARIO")
			;;
	esac
	name=$p$suffix
	record_workload "$RECORD_PERF" record -q "${event_args[@]}" --call-graph "dwarf,$STACK" \
		"${record_args[@]}" "${prog_record_args[@]}" -o "$DATA/$name.data" -- "${workload[@]}"
done

all_data=()
other_data=()
dwp_data=()
for p in "$@"; do
	all_data+=("$DATA/$p$suffix.data")
	case $p in
		dwp-mixed | dwp-mixed-loose | compact-mold-*) dwp_data+=("$DATA/$p$suffix.data") ;;
		*) other_data+=("$DATA/$p$suffix.data") ;;
	esac
done
status=0
if [ "${#other_data[@]}" -gt 0 ]; then
	./tools/compare.py --perf "$PERF" "${compare_args[@]}" "${other_data[@]}" || status=$?
fi
if [ "${#dwp_data[@]}" -gt 0 ]; then
	dwp_cache=$(mktemp -d)
	./tools/compare.py --perf "$PERF" --buildid-dir "$dwp_cache" "${compare_args[@]}" "${dwp_data[@]}" || status=$?
fi
case $SCENARIO in
	namespace_hops | namespace_single)
		python3 experiments/mappings/check.py --strict --perf "$PERF" "$DATA/namespace-hops$suffix" || status=$?
		;;
esac
if [ -n "$BRANCHES" ]; then
	echo
	./tools/check_branches.py --perf "$PERF" "${all_data[@]}" || status=$?
fi
exit "$status"
