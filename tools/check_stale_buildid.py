# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check stale build-ID replays against the same samples without files."""

import argparse
import sys
from pathlib import Path

from compare import SCENARIOS, check_scenario, fmt, parse

EXPECTED = SCENARIOS["c_shlib"]


def read_samples(path, sampled=None):
    try:
        samples = parse(path.read_text(), keep_ip=True, strict=True)
    except ValueError as err:
        raise ValueError(f"{path.name}: {err}") from err
    if sampled is not None and samples.keys() != sampled.keys():
        missing = sampled.keys() - samples.keys()
        extra = samples.keys() - sampled.keys()
        raise ValueError(f"{path.name}: {len(missing)} missing and {len(extra)} extra samples")
    return samples


def check_rejection(sampled, control, candidate):
    for key, chain in candidate.items():
        baseline = control[key]
        if any(symbol in EXPECTED for symbol, _, _ in chain):
            reason = "named a workload function"
        elif chain == baseline:
            continue
        # With no files perf can print just a sample header. A mismatched
        # file can expose the recorded IP without supplying any callers.
        elif (
            not baseline and len(chain) == 1 and chain[0][0] == "[unknown]"
            and sampled[key] and chain[0][2] == sampled[key][0][2]
        ):
            continue
        else:
            reason = "differs from the empty control"
        tid, time, occurrence = key
        print(f"ERROR: tid {tid} at {time} (occurrence {occurrence + 1}) {reason}")
        print(f"  control:  {' < '.join(map(fmt, baseline)) or '<empty>'}")
        print(f"  observed: {' < '.join(map(fmt, chain)) or '<empty>'}")
        return False
    return True


def check(sampled_path, control_path, candidate_path, good_path=None):
    sampled = read_samples(sampled_path)
    keys = [key for key, chain in sampled.items() if chain and chain[0][0] == EXPECTED[0]]
    if not keys:
        raise ValueError(f"{sampled_path.name}: no samples in {EXPECTED[0]}")
    control = read_samples(control_path, sampled)
    candidate = read_samples(candidate_path, sampled)
    exercised = True
    if good_path is not None:
        good = read_samples(good_path, sampled)
        if not check_scenario(good_path.name, "c_shlib", good, keys, EXPECTED):
            exercised = False
        elif not any(len(good[key]) > len(control[key]) for key in keys):
            print("ERROR: the matching cache added no callers to spin samples")
            exercised = False
    if not check_rejection(sampled, control, candidate):
        return False
    if not exercised:
        print("not exercised: the matching cache failed the positive control")
        return False
    print(f"ok: {candidate_path.name} matched the control for all {len(sampled)} samples")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sampled", type=Path)
    parser.add_argument("control", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--good", type=Path)
    args = parser.parse_args()
    try:
        sys.exit(0 if check(args.sampled, args.control, args.candidate, args.good) else 1)
    except (OSError, ValueError) as err:
        sys.exit(str(err))
