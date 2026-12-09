#!/bin/bash
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=${OUT:-${REPO:?Set REPO to the perf-backtrace-test-progs checkout}/build/unwind-experiments}/hotspot
record=${RECORD_PERF:-${PERF:-perf}}
apath=${JVMTI_AGENT:?Set JVMTI_AGENT to the absolute path of libperf-jvmti.so}
mkdir -p "$out"
cd "$out"
java -m jdk.compiler/com.sun.tools.javac.Main -d . "$here/Chain.java"
for mode in platform virtual; do
  for setting in on off; do
    d="$PWD/$mode-$setting"
    mkdir -p "$d"
    if test "$setting" = on; then fp=+; else fp=-; fi
    (
      cd "$d"
      export JITDUMPDIR="$d"
      "$record" record -N -q --clockid mono -e cpu-clock:u -F 499 --call-graph dwarf,8192 -o raw.data -- \
          java "-agentpath:$apath" -Xms32m -Xmx64m -Xbatch -XX:-TieredCompilation \
          "-XX:${fp}PreserveFramePointer" '-XX:CompileCommand=dontinline,Chain::*' -cp .. Chain "$mode" >log 2>&1
      "$record" inject --jit -i raw.data -o jit.data >>log 2>&1
    )
  done
done
