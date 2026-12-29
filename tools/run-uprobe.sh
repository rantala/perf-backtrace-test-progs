#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record uprobe workloads with uprobes attached and check both unwinders:
#   uretprobe:    sample cycles while a uretprobe on uprobe_mid is pending, so
#                 the return address on the stack points to [uprobes]
#   uprobe_entry: sample a uprobe on uprobe_target's leading 10-byte NOP
# Before attaching probes, verify executable segment bias and `perf probe -D`
# file offsets when both the GNU ld control and a biased PIE are selected.
# `perf probe` needs root. PROBE_PERF selects the perf binary (or a sudo
# wrapper) that adds and removes the probes.

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
PROBE_PERF=${PROBE_PERF:-$RECORD_PERF}
ROUNDS=${ROUNDS:-40}
if ! [[ $ROUNDS =~ ^[1-9][0-9]*$ ]]; then
	echo "ROUNDS must be a positive integer" >&2
	exit 2
fi
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}
DATA=${DATA:-data}
GROUP=${GROUP:-uprobe_fixture_$$}

if [ "$#" -gt 0 ]; then
	programs=("$@")
else
	programs=(uprobe-workload)
	for optional in uprobe-workload-lld uprobe-workload-mold; do
		[ -f "bin/$optional" ] && programs+=("$optional")
	done
fi

for prog in "${programs[@]}"; do
	if [[ ! -x "bin/$prog" ]]; then
		echo "Build the workload with make bin/$prog" >&2
		exit 1
	fi
done

has_control=0
biased=()
for prog in "${programs[@]}"; do
	if [ "$prog" = uprobe-workload ]; then
		has_control=1
	else
		biased+=("bin/$prog")
	fi
done
if [ "$has_control" -eq 1 ] && [ "${#biased[@]}" -gt 0 ]; then
	python3 tools/check_uprobe_offset.py --perf "$RECORD_PERF" bin/uprobe-workload "${biased[@]}"
fi

mkdir -p -- "$DATA"
read -ra probe_cmd <<<"$PROBE_PERF"
# Remove only the events this run added. The default group name includes
# the shell's PID, so concurrent runs and existing probes are left alone.
added=()
# shellcheck disable=SC2329  # Called by the EXIT trap.
cleanup() {
	local event
	for event in "${added[@]}"; do
		"${probe_cmd[@]}" probe -q -d "$event" || true
	done
}
trap cleanup EXIT

status=0
for prog in "${programs[@]}"; do
	bin=$(realpath "bin/$prog")
	tag=$(printf '%s' "$prog" | tr -c '[:alnum:]' '_' | tr -s '_')
	tag=${tag#_}
	tag=${tag%_}
	# perf probe unconditionally appends __return to %return probe names.
	mid_spec="$GROUP:${tag}_mid"
	mid_event="${mid_spec}__return"
	target_event="$GROUP:${tag}_target"
	"${probe_cmd[@]}" probe -q -x "$bin" -a "$mid_spec=uprobe_mid%return"
	added+=("$mid_event")
	"${probe_cmd[@]}" probe -q -x "$bin" -a "$target_event=uprobe_target"
	added+=("$target_event")

	# The uretprobe event only has to be enabled. Its own samples land in
	# uprobe_outer, so they do not count as samples in spin.
	"$RECORD_PERF" record -q -e "$EVENT" -e "$mid_event/period=1,call-graph=no/" -F "$FREQ" \
		--call-graph "dwarf,$STACK" -o "$DATA/$prog.uretprobe.data" -- "$bin" "$ROUNDS" uretprobe
	python3 tools/check_uprobe_events.py --perf "$PERF" --event "$mid_event" \
		--expected "$ROUNDS" --symbol uprobe_outer "$DATA/$prog.uretprobe.data" || status=1
	python3 tools/compare.py --perf "$PERF" --scenario uretprobe "$DATA/$prog.uretprobe.data" || status=1

	"$RECORD_PERF" record -q -e "$target_event" -c 1 \
		--call-graph "dwarf,$STACK" -o "$DATA/$prog.uprobe_entry.data" -- "$bin" "$ROUNDS" uprobe_entry
	python3 tools/check_uprobe_events.py --perf "$PERF" --event "$target_event" \
		--expected "$((ROUNDS * 20))" --symbol uprobe_target --exact-total "$DATA/$prog.uprobe_entry.data" || status=1
	python3 tools/compare.py --perf "$PERF" --scenario uprobe_entry "$DATA/$prog.uprobe_entry.data" || status=1
done
exit "$status"
