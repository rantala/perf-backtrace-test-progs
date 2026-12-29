#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Verify ordered --unwind-style fallback (first,second) against single replays."""

import argparse
import sys
from pathlib import Path

from compare import STYLES, count_unparsed, fmt, perf_script


def describe(chain):
    if chain is None:
        return "<missing sample>"
    return " < ".join(map(fmt, chain)) or "<empty>"


def check_fallback(
    name, first_name, second_name, first, second, combo, *, examples=3, require_fallback=False,
):
    if not first:
        print(f"{name} ({first_name},{second_name}): no recorded samples")
        return False
    ok = True
    for label, samples in ((first_name, first), (second_name, second), (f"{first_name},{second_name}", combo)):
        if count := count_unparsed(samples):
            print(f"{name} {label}: {count} <unparsed> frame(s)")
            ok = False
    keys = sorted(first.keys() | second.keys() | combo.keys())
    matched = 0
    kept_first = 0
    fell_back = 0
    both_empty = 0
    unpaired = 0
    shown = 0
    for key in keys:
        if not (key in first and key in second and key in combo):
            unpaired += 1
            if shown < examples:
                shown += 1
                tid, stamp, occ = key
                print(f"  {name}: unpaired TID {tid} at {stamp}, occurrence {occ + 1}")
                print(f"    {first_name}: {describe(first.get(key))}")
                print(f"    {second_name}: {describe(second.get(key))}")
                print(f"    combo: {describe(combo.get(key))}")
            continue
        if not first[key] and not second[key]:
            both_empty += 1
            if shown < examples:
                shown += 1
                tid, stamp, occ = key
                print(f"  {name}: empty in both backends for TID {tid} at {stamp}, occurrence {occ + 1}")
                print(f"    combo: {describe(combo[key])}")
            continue
        expected = first[key] if first[key] else second[key]
        if first[key]:
            kept_first += 1
        else:
            fell_back += 1
        if combo[key] == expected:
            matched += 1
        elif shown < examples:
            shown += 1
            tid, stamp, occ = key
            print(f"  {name}: mismatch TID {tid} at {stamp}, occurrence {occ + 1}")
            print(f"    {first_name}: {describe(first[key])}")
            print(f"    {second_name}: {describe(second[key])}")
            print(f"    combo: {describe(combo[key])}")
    extra = f", both empty {both_empty}" if both_empty else ""
    print(
        f"{name} ({first_name},{second_name}): {matched}/{len(first)} matched "
        f"(kept {kept_first}, fell back {fell_back}{extra})"
    )
    if both_empty:
        print(f"  {both_empty} sample(s) had empty chains in both {first_name} and {second_name}")
        ok = False
    if require_fallback and fell_back == 0:
        print(f"  fallback from {first_name} to {second_name} was never exercised")
        ok = False
    if unpaired:
        print(f"  {unpaired} unpaired sample(s) across replays")
        ok = False
    return ok and matched == len(first)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("--first", choices=STYLES, default="libunwind")
    parser.add_argument("--second", choices=STYLES, default="libdw")
    parser.add_argument("--require-fallback", action="store_true",
                        help="fail unless at least one empty first chain fell back to a nonempty second chain")
    parser.add_argument("--symfs")
    parser.add_argument("--buildid-dir")
    parser.add_argument("--examples", type=int, default=3)
    parser.add_argument("data", nargs="+", help="DWARF perf.data recordings")
    args = parser.parse_args()
    if args.first == args.second:
        parser.error("--first and --second must differ")
    combo_style = f"{args.first},{args.second}"
    seen_losses = set()
    ok = True
    try:
        for data in args.data:
            name = Path(data).name.removesuffix(".data")
            first, _ = perf_script(
                args.perf, data, args.first, keep_ip=True, symfs=args.symfs,
                buildid_dir=args.buildid_dir, no_inline=True, seen_losses=seen_losses,
            )
            second, _ = perf_script(
                args.perf, data, args.second, keep_ip=True, symfs=args.symfs,
                buildid_dir=args.buildid_dir, no_inline=True, seen_losses=seen_losses,
            )
            combo, _ = perf_script(
                args.perf, data, combo_style, keep_ip=True, symfs=args.symfs,
                buildid_dir=args.buildid_dir, no_inline=True, seen_losses=seen_losses,
            )
            ok &= check_fallback(
                name, args.first, args.second, first, second, combo,
                examples=args.examples, require_fallback=args.require_fallback,
            )
    except (OSError, ValueError, RuntimeError) as err:
        sys.exit(str(err))
    if seen_losses:
        print("unwind-fallback: perf reported lost samples or chunks during replay")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
