# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Compare callchain coverage across independent runs of a frame pointer build."""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from compare import complete, parse


def recorded_mode(attrs):
    if "STACK_USER" in attrs:
        return "dwarf"
    if "defer_callchain: 1" in attrs:
        return "fp,defer"
    if "CALLCHAIN" in attrs:
        return "fp"
    return "no callchain"


def summarize(samples):
    # Include empty chains in every denominator so lost callers stay visible.
    n = len(samples)
    depth = sum(len(chain) for chain in samples.values())
    if not depth:
        raise ValueError(f"no user frames in {n} sample(s)")
    callers = sum(len(chain) > 1 for chain in samples.values())
    roots = sum(complete(chain) for chain in samples.values())
    return n, depth / n, 100 * callers / n, 100 * roots / n


def report(perf, prefix):
    if not Path(f"{prefix}.complete").is_file():
        raise ValueError(f"{prefix}: incomplete recording set, record all three modes again")
    print(f"{Path(prefix).name:<22} {'samples':>8} {'depth':>8} {'caller':>9} {'root':>9}")
    for mode in ("dwarf", "fp", "fp,defer"):
        data = f"{prefix}.{mode}.data"
        # Guard against replaying an ordinary FP recording as a deferred one.
        attrs = subprocess.check_output([perf, "evlist", "-v", "-i", data], text=True)
        actual = recorded_mode(attrs)
        if actual != mode:
            raise ValueError(f"{data}: expected {mode}, perf evlist -v shows {actual}")
        output = subprocess.check_output(
            [perf, "script", "--ns", "--no-inline", "-i", data, "-F", "tid,time,ip,sym,dso"],
            env=dict(os.environ, DEBUGINFOD_URLS=""),
            text=True,
        )
        try:
            n, depth, callers, roots = summarize(parse(output))
        except ValueError as err:
            raise ValueError(f"{data}: {err}") from err
        print(f"  {mode:<20} {n:8} {depth:8.2f} {callers:8.1f}% {roots:8.1f}%")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("prefix", help="common path before .dwarf.data, .fp.data and .fp,defer.data")
    args = parser.parse_args()
    try:
        report(args.perf, args.prefix)
    except (OSError, ValueError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))
