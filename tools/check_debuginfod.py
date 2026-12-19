# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check the stripped workload replay without debuginfod."""

import sys
from collections import Counter
from pathlib import Path

from compare import SCENARIOS, parse


def check_control(text):
    samples = parse(text, strict=True)
    workload = {"c-debuginfod", "libwork-debuginfod.so"}
    hits = sum(bool(chain) and Path(chain[0][1]).name in workload for chain in samples.values())
    if not hits:
        raise ValueError("control recording had no samples mapped in the workload")
    chains = Counter(tuple(frame[0] for frame in chain) for chain in samples.values())
    for chain, count in chains.most_common(5):
        print(f"{count:7} {' < '.join(chain) or '<empty>'}")
    print(f"control workload samples: {hits}")
    callers = set(SCENARIOS["c_shlib"][1:-1])
    for chain in chains:
        if callers.intersection(chain):
            raise ValueError(f"control recovered stripped callers without debuginfod: {' < '.join(chain)}")


if __name__ == "__main__":
    try:
        check_control(sys.stdin.read())
    except ValueError as err:
        sys.exit(str(err))
