#!/bin/bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Record bin/uprobe-workload with uprobes attached and check both unwinders:
#   uretprobe:    sample cycles while a uretprobe on uprobe_mid is pending, so
#                 the return address on the stack points to [uprobes]
#   uprobe_entry: sample a uprobe on uprobe_target's leading 10-byte NOP
# `perf probe` needs root. PROBE_PERF selects the perf binary (or a sudo
# wrapper) that adds and removes the probes.

set -euo pipefail

cd "$(dirname "$0")/.."
PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
PROBE_PERF=${PROBE_PERF:-$RECORD_PERF}
ROUNDS=${ROUNDS:-40}
FREQ=${FREQ:-997}
STACK=${STACK:-65528}
EVENT=${EVENT:-cycles:u}
DATA=${DATA:-data}
GROUP=${GROUP:-uprobe_fixture_$$}

bin=$(realpath bin/uprobe-workload)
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
"${probe_cmd[@]}" probe -q -x "$bin" -a "$GROUP:mid_ret=uprobe_mid%return"
added+=("$GROUP:mid_ret")
"${probe_cmd[@]}" probe -q -x "$bin" -a "$GROUP:target=uprobe_target"
added+=("$GROUP:target")

status=0
# The uretprobe event only has to be enabled. Its own samples land in
# uprobe_outer, so they do not count as samples in spin.
"$RECORD_PERF" record -q -e "$EVENT" -e "$GROUP:mid_ret/period=1,call-graph=no/" -F "$FREQ" \
	--call-graph "dwarf,$STACK" -o "$DATA/uprobe-workload.uretprobe.data" -- "$bin" "$ROUNDS" uretprobe
python3 tools/compare.py --perf "$PERF" --scenario uretprobe "$DATA/uprobe-workload.uretprobe.data" || status=1

"$RECORD_PERF" record -q -e "$GROUP:target" -c 1 \
	--call-graph "dwarf,$STACK" -o "$DATA/uprobe-workload.uprobe_entry.data" -- "$bin" "$ROUNDS" uprobe_entry
python3 tools/compare.py --perf "$PERF" --scenario uprobe_entry "$DATA/uprobe-workload.uprobe_entry.data" || status=1
exit "$status"
