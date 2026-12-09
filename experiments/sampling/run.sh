#!/bin/bash
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
out=$(mktemp -d)
cd "$out"
printf 'Recording in %s\n' "$out"
report=${PERF:-perf}
record=${RECORD_PERF:-$report}
flags=(-O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -fno-pie -no-pie)
addr() {
    nm -n "$1" | awk -v sym="$2" '$3 == sym {print "0x" $1}' | sed -E 's/^0x0+/0x/'
}
for side in above below; do
    slot=0
    if [[ $side == below ]]; then slot=-8; fi
    name=redzone-$side
    gcc "${flags[@]}" -DSAVE_SLOT="$slot" -o "$name" "$src"/redzone.{c,S}
    probe=$(addr "$name" rz_probe)
    handler=$(addr "$name" rz_handler)
    "$record" record -N -q -m 1024 -c 1 -e "mem:$probe:x" -e "mem:$handler:x" \
        --call-graph dwarf,16384 -o "$name-full.data" -- "./$name"
    for style in libdw libunwind; do
        "$report" script --unwind-style="$style" -i "$name-full.data" -F tid,time,event,ip,sym,dso \
            > "$name-full.$style.txt"
    done
done
gcc "${flags[@]}" -o restart "$src"/restart.{c,S}
handler=$(addr restart sr_handler)
for mode in on off; do
    data=restart-$mode.data
    "$record" record -N -q -m 1024 -c 1 -e context-switches -e "mem:$handler:x" \
        --call-graph dwarf,16384 -o "$data" -- ./restart "$mode"
    "$report" script --ns --hide-call-graph -i "$data" -F tid,time,event,ip,sym,dso,uregs > "restart-$mode.raw.txt"
    for style in libdw libunwind; do
        "$report" script --ns --unwind-style="$style" -i "$data" -F tid,time,event,ip,sym,dso \
            > "restart-$mode.$style.txt"
    done
done
python3 "$src/verify.py"
