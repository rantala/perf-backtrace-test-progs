#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check exact caller addresses after a low-mapped self-exec."""

import argparse
import sys
from pathlib import Path

from compare import STYLES, count_unparsed, fmt, perf_script


def read_expected(path):
    parts = Path(path).read_text(encoding="utf-8").split()
    if len(parts) != 5 or not parts[0].isdigit() or int(parts[0]) <= 0:
        raise ValueError(f"{path}: expected 'pid leaf_start leaf_end caller_ip main_ip'")
    pid = parts[0]
    try:
        leaf_start, leaf_end, caller_ip, main_ip = (int(value, 16) for value in parts[1:])
    except ValueError as err:
        raise ValueError(f"{path}: invalid hex address") from err
    if leaf_start <= 0 or leaf_end <= leaf_start or caller_ip <= 0 or main_ip <= 0:
        raise ValueError(f"{path}: expected positive addresses with leaf_start < leaf_end")
    return pid, leaf_start, leaf_end, caller_ip, main_ip


def check(perf, data, expected_path):
    pid, leaf_start, leaf_end, caller_ip, main_ip = read_expected(expected_path)
    seen_losses = set()
    sampled, _ = perf_script(perf, data, keep_ip=True, seen_losses=seen_losses)
    ok = True
    if count := count_unparsed(sampled):
        print(f"sample IPs: {count} <unparsed> frame(s)")
        ok = False
    keys = sorted(
        key for key, chain in sampled.items()
        if key[0] == pid and chain and chain[0][2] is not None and leaf_start <= chain[0][2] < leaf_end
    )
    if not keys:
        raise ValueError(f"no samples in exec_leaf [{leaf_start:#x}, {leaf_end:#x}) for PID {pid}")

    bad_sampled = sum(sampled[key][0][0] != "exec_leaf" for key in keys)
    if bad_sampled:
        print(f"sample IPs: {bad_sampled}/{len(keys)} sample(s) in exec_leaf range did not resolve to exec_leaf")
        ok = False

    want_caller = ("exec_caller", caller_ip)
    want_main = ("main", main_ip)
    for style in STYLES:
        samples, _ = perf_script(perf, data, style, keep_ip=True, no_inline=True, seen_losses=seen_losses)
        if count := count_unparsed(samples):
            print(f"{style}: {count} <unparsed> frame(s)")
            ok = False
        matched = 0
        missing = 0
        example = None
        for key in keys:
            if key not in samples:
                missing += 1
                continue
            chain = samples[key]
            if (
                len(chain) >= 3
                and chain[0][0] == "exec_leaf"
                and chain[0][2] is not None
                and leaf_start <= chain[0][2] < leaf_end
                and (chain[1][0], chain[1][2]) == want_caller
                and (chain[2][0], chain[2][2]) == want_main
            ):
                matched += 1
            elif example is None:
                example = chain
        print(f"{style}: {matched}/{len(keys)} chains matched exact caller addresses")
        if missing:
            print(f"  missing {missing} sample(s) from {style} output")
        if example is not None:
            print(f"  expected: exec_leaf < exec_caller {caller_ip:#x} < main {main_ip:#x}")
            print(f"  observed: {' < '.join(map(fmt, example)) or '<empty>'}")
        if matched != len(keys) or missing:
            ok = False
    if seen_losses:
        print("exec-self: perf reported lost samples or chunks during replay")
        ok = False
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("data", type=Path)
    parser.add_argument("expected", type=Path)
    args = parser.parse_args()
    try:
        return 0 if check(args.perf, args.data, args.expected) else 1
    except (OSError, ValueError, RuntimeError) as err:
        sys.exit(str(err))


if __name__ == "__main__":
    sys.exit(main())
