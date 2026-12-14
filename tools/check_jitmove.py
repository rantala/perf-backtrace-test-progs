# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check symbolization and caller recovery after a JIT code move or address reuse."""

import argparse
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from compare import STYLES, perf_script


def read_ranges(path, reuse):
    rows = []
    for line in path.read_text().splitlines():
        parts = line.split()
        if parts and parts[0] == "pid" and len(parts) == 2 and parts[1].isdigit():
            continue
        phase, start, end, *times = parts
        if len(times) != int(reuse):
            raise ValueError("expected a load timestamp only with --reuse")
        rows.append((phase, int(start, 16), int(end, 16), int(times[0]) if reuse else 0))
    if [row[0] for row in rows] != ["before", "after"]:
        raise ValueError("expected before and after ranges")
    _, first, first_end, first_ns = rows[0]
    _, second, second_end, second_ns = rows[1]
    if not (first < first_end and second < second_end):
        raise ValueError("expected nonempty ranges")
    if reuse:
        if first != second or first_end != second_end or not 0 < first_ns < second_ns:
            raise ValueError("expected identical code ranges and increasing load times")
    elif first < second_end and second < first_end:
        raise ValueError("the two code ranges overlap")
    return rows


def phase_hits(sampled, start, end, load_ns, next_ns):
    hits = {}
    for key, frames in sampled.items():
        if not frames or not start <= frames[0][2] < end:
            continue
        if load_ns:
            # perf script --ns prints CLOCK_MONOTONIC seconds with nine decimals.
            when = Decimal(key[1]) * 1_000_000_000
            if when < load_ns or (next_ns and when >= next_ns):
                continue
        hits[key] = frames[0]
    return hits


def check_elf(path, offsets, before):
    sections = subprocess.check_output(["readelf", "-WS", path], text=True).split()
    if (".eh_frame" in sections) != before or (".eh_frame_hdr" in sections) != before:
        raise ValueError(f"{path}: unexpected unwind sections")
    # Check the line table at actual sampled offsets, independent of the ELF load bias.
    locations = subprocess.check_output(
        ["addr2line", "-e", path, "-j", ".text", *map(hex, offsets)], text=True
    ).splitlines()
    loop = "jitmove.pseudo:11" if before else "jitmove.pseudo:21"
    if loop not in locations:
        raise ValueError(f"{path}: no samples on {loop}")
    print(f"  {path.name}: {loop}, {'with' if before else 'without'} unwind info")


def check(args):
    ranges = read_ranges(args.ranges, args.reuse)
    sampled, _ = perf_script(args.perf, args.data, keep_ip=True)
    phases = {}
    dsos = set()
    ok = True
    for phase, start, end, load_ns in ranges:
        before = phase == "before"
        name = "jitmove_spin" if before or not args.reuse else "jitreuse_spin"
        hits = phase_hits(sampled, start, end, load_ns, ranges[1][3] if before else 0)
        phases[phase] = (name, hits)
        resolved = [
            frame for frame in hits.values()
            if frame[0] == name and Path(frame[1]).name.startswith("jitted-")
        ]
        files = {Path(frame[1]) for frame in resolved}
        dsos.update(files)
        print(f"{phase}: {len(resolved)}/{len(hits)} samples resolve to {name}")
        if len(files) != 1 or len(hits) != len(resolved):
            ok = False
        elif args.reuse:
            offsets = {frame[2] - start for frame in resolved}
            elf_file = files.pop()
            if args.require_tmp and not str(elf_file).startswith("/tmp/jitted-"):
                print(
                    f"{phase}: expected /tmp/jitted-*.so path under --require-tmp, got {elf_file}",
                    file=sys.stderr,
                )
                ok = False
                continue
            elf_path = (
                elf_file
                if elf_file.is_absolute() and elf_file.exists()
                else args.data.parent / elf_file.name
            )
            check_elf(elf_path, offsets, before)

    expected = 2 if args.reuse else 1
    if len(dsos) != expected:
        print(f"Expected {expected} generated ELF file(s), saw {len(dsos)}", file=sys.stderr)
        ok = False

    for style in STYLES:
        try:
            samples, _ = perf_script(args.perf, args.data, style)
        except RuntimeError as err:
            print(err, file=sys.stderr)
            ok = False
            continue
        for phase, (name, hits) in phases.items():
            leaves = callers = 0
            for key, frame in hits.items():
                chain = samples.get(key, ())
                if not chain or chain[0][:2] != (name, frame[1]):
                    continue
                leaves += 1
                if len(chain) >= 2 and chain[1][0] == "jitmove_caller":
                    callers += 1
            print(f"  {style} {phase}: jitmove_caller {callers}/{len(hits)}")
            if args.strict:
                expected_callers = len(hits) if phase == "before" else 0
                if leaves != len(hits) or callers != expected_callers:
                    print(
                        f"{style} {phase}: expected {len(hits)} matching leaves and "
                        f"{expected_callers} callers, got {leaves} and {callers}",
                        file=sys.stderr,
                    )
                    ok = False
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("--reuse", action="store_true", help="check two loads at one address")
    parser.add_argument("--strict", action="store_true", help="require callers only before reuse")
    parser.add_argument(
        "--require-tmp",
        action="store_true",
        help="require resolved jitted-*.so paths to live directly under /tmp/jitted-",
    )
    parser.add_argument("data", type=Path, help="injected perf.data")
    parser.add_argument("ranges", type=Path, help="the workload's before/after address ranges")
    args = parser.parse_args()
    if args.strict and not args.reuse:
        parser.error("--strict requires --reuse")
    try:
        return 0 if check(args) else 1
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))


if __name__ == "__main__":
    sys.exit(main())
