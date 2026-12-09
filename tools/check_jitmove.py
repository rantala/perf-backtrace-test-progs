# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Report symbolization and caller recovery at both addresses of a moved JIT function."""

import argparse
import sys
from pathlib import Path

from compare import STYLES, perf_script


def read_ranges(path):
    rows = []
    for line in path.read_text().splitlines():
        phase, start, end = line.split()
        rows.append((phase, int(start, 16), int(end, 16)))
    if [row[0] for row in rows] != ["before", "after"]:
        raise ValueError("expected before and after ranges")
    _, first, first_end = rows[0]
    _, second, second_end = rows[1]
    if not (first < first_end and second < second_end):
        raise ValueError("expected nonempty ranges")
    if first < second_end and second < first_end:
        raise ValueError("the two code ranges overlap")
    return rows


def jit_spin(frame):
    return frame[0] == "jitmove_spin" and Path(frame[1]).name.startswith("jitted-")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("data", help="injected perf.data")
    parser.add_argument("ranges", type=Path, help="the workload's before/after address ranges")
    args = parser.parse_args()
    try:
        ranges = read_ranges(args.ranges)
        sampled, _ = perf_script(args.perf, args.data, keep_ip=True)
    except (OSError, ValueError, RuntimeError) as err:
        sys.exit(str(err))

    phases = {}
    dsos = set()
    ok = True
    for phase, start, end in ranges:
        hits = {
            key: frames[0]
            for key, frames in sampled.items()
            if frames and start <= frames[0][2] < end
        }
        phases[phase] = hits.keys()
        resolved = [frame for frame in hits.values() if jit_spin(frame)]
        dsos.update(frame[1] for frame in resolved)
        print(f"{phase} move: {len(resolved)}/{len(hits)} samples resolve to jitmove_spin")
        if not hits or len(hits) != len(resolved):
            ok = False

    if len(dsos) > 1:
        print("The two addresses resolved to different generated ELF files", file=sys.stderr)
        ok = False

    for style in STYLES:
        try:
            samples, _ = perf_script(args.perf, args.data, style)
        except RuntimeError as err:
            print(err, file=sys.stderr)
            ok = False
            continue
        for phase, keys in phases.items():
            callers = 0
            for key in keys:
                chain = samples.get(key, ())
                if len(chain) >= 2 and jit_spin(chain[0]) and chain[1][0] == "jitmove_caller":
                    callers += 1
            print(f"  {style} {phase}: jitmove_caller {callers}/{len(keys)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
