#!/usr/bin/env bash
set -euo pipefail

# CD into the scripts' directory or pass an absolute path when invoking this script.
# The output directory is always new. Executables must stay there to replay perf.data.
src_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
out_dir=$(mktemp -d "${TMPDIR:-/tmp}/perf-image-probes.XXXXXX")
printf '%s\n' "$out_dir"
cd "$out_dir"

PERF=${PERF:-perf}
RECORD_PERF=${RECORD_PERF:-$PERF}
CC=${CC:-gcc}
export DEBUGINFOD_URLS=
features=$("$PERF" version --build-options)
for feature in libdw-dwarf-unwind libunwind; do
    if ! grep -Eq "^[[:space:]]*$feature: \\[ on" <<< "$features"; then
        echo "$PERF requires $feature for offline reporting" >&2
        exit 1
    fi
done

cflags=(-O2 -g -Wall -Wextra -Werror -fomit-frame-pointer)
mkdir before after contiguous-before contiguous-after
for side in before after; do
    phase=1
    if [[ $side == after ]]; then
        phase=2
    fi
    common=("${cflags[@]}" -fno-optimize-sibling-calls -no-pie -Wl,--build-id=sha1
            "-DPHASE=$phase" "$src_dir/phase.c" "$src_dir/spin.S" -pthread)
    "$CC" "${common[@]}" -Wl,--section-start=.phase_leaf=0x500000 -o "$side/image"
    "$CC" "${common[@]}" "-Wl,-T,$src_dir/contiguous.ld" -o "contiguous-$side/image"
done
"$CC" "${cflags[@]}" -fPIC -shared "$src_dir/ns-hop.c" -o ns-hop.so
"$CC" "${cflags[@]}" -fno-optimize-sibling-calls "$src_dir/namespaces.c" -ldl -o namespaces
cp ns-hop.so ns-hop-copy.so

capture() {
    local name=$1
    shift
    "$RECORD_PERF" record --no-buildid-cache -k mono -e cpu-clock:u -F 499 \
        --call-graph dwarf,8192 -o "$name.data" -- "$@" > "$name.phases"
    local fields=(--ns -i "$name.data" -F tid,time,ip,sym,dso)
    "$PERF" script "${fields[@]}" --hide-call-graph > "$name.sample"
    for style in libdw libunwind; do
        "$PERF" script "${fields[@]}" --unwind-style="$style" > "$name.$style"
    done
    python3 "$src_dir/check.py" "$name" | tee "$name.summary"
}

capture namespaces ./namespaces ./ns-hop.so
capture namespaces-single ./namespaces ./ns-hop.so --single
capture namespaces-copy ./namespaces ./ns-hop.so ./ns-hop-copy.so
capture contiguous-leader ./contiguous-before/image ./contiguous-after/image --leader
capture contiguous-worker ./contiguous-before/image ./contiguous-after/image
capture isolated-normal ./contiguous-after/image
capture isolated-gap ./after/image
printf 'Recordings and text reports in %s\n' "$out_dir"
