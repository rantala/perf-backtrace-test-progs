# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check process-specific symbol and caller resolution at a shared address."""

import argparse
import sys
from decimal import Decimal
from pathlib import Path

from compare import STYLES, perf_script


def resolve_prefix(directory, explicit):
    if explicit is not None:
        prefix = explicit
    elif (directory / "prefix").is_file():
        prefix = (directory / "prefix").read_text().strip()
    else:
        prefix = "same-address"
    if not prefix or "/" in prefix or ".." in prefix:
        raise ValueError(f"invalid executable prefix: {prefix!r}")
    return prefix


def check(perf, directory, prefix=None):
    prefix = resolve_prefix(directory, prefix)
    pids = {}
    ranges = set()
    for variant in ("a", "b"):
        pid, start, end = (directory / f"{variant}.range").read_text().split()
        pids[pid] = variant
        ranges.add((int(start, 16), int(end, 16)))
    if len(pids) != 2 or len(ranges) != 1:
        raise ValueError("expected distinct worker PIDs and identical code ranges")
    start, end = ranges.pop()
    data = directory / "perf.data"
    seen_losses = set()
    sampled, _ = perf_script(perf, data, keep_ip=True, seen_losses=seen_losses)
    hits = {}
    intervals = []
    for pid, variant in pids.items():
        hits[pid] = [
            key for key, chain in sampled.items()
            if key[0] == pid and chain and start <= chain[0][2] < end
        ]
        if not hits[pid]:
            raise ValueError(f"no samples in spin_{variant} for PID {pid}")
        times = [Decimal(key[1]) for key in hits[pid]]
        intervals.append((min(times), max(times)))
    if max(first for first, _ in intervals) >= min(last for _, last in intervals):
        raise ValueError("worker samples do not overlap in time; increase ROUNDS")

    ok = True
    for style in (None, *STYLES):
        samples = sampled if style is None else perf_script(perf, data, style, seen_losses=seen_losses)[0]
        for pid, variant in pids.items():
            exe = f"{prefix}-{variant}"
            expected = [(f"spin_{variant}", exe)]
            if style:
                expected.extend([(f"caller_{variant}", exe), ("main", exe)])
            matched = 0
            for key in hits[pid]:
                frames = samples.get(key, ())[:len(expected)]
                if [(symbol, Path(dso).name) for symbol, dso, _ in frames] == expected:
                    matched += 1
            total = len(hits[pid])
            print(f"{style or 'sample IP'} PID {pid}: {matched}/{total} matched {exe}")
            ok &= matched == total
    if seen_losses:
        print("same-address: perf reported lost samples or chunks during replay")
        ok = False
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("--prefix", help="executable prefix before -a and -b")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        sys.exit(0 if check(args.perf, args.directory, args.prefix) else 1)
    except (OSError, ValueError, RuntimeError) as err:
        sys.exit(str(err))
