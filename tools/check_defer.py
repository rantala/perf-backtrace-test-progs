# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Compare callchain coverage across independent runs of a frame pointer build."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

from check_cases import spin_fp_ranges
from compare import SCENARIOS, STYLES, check_scenario, complete, count_unparsed, parse, perf_script, warn_lost


def perf_env():
    return dict(os.environ, DEBUGINFOD_URLS="", PERF_CONFIG=os.devnull, LC_ALL="C")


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
    if count := count_unparsed(samples):
        raise ValueError(f"{count} <unparsed> frame(s)")
    n = len(samples)
    depth = sum(len(chain) for chain in samples.values())
    if not depth:
        raise ValueError(f"no user frames in {n} sample(s)")
    callers = sum(len(chain) > 1 for chain in samples.values())
    roots = sum(complete(chain) for chain in samples.values())
    return n, depth / n, 100 * callers / n, 100 * roots / n


def deferred_records(perf, data):
    # Stream the raw dump. A DWARF recording can include 64 KiB per sample.
    cmd = [perf, "script", "-D", "-i", data]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, env=perf_env()) as proc:
        count = sum(b": PERF_RECORD_CALLCHAIN_DEFERRED(" in line for line in proc.stdout)
    if proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, cmd)
    return count


def check_deferred(mode, count):
    if (mode == "fp,defer") != bool(count):
        raise ValueError(f"{mode}: unexpected PERF_RECORD_CALLCHAIN_DEFERRED count {count}")


def read_samples(perf, data, *, offsets=False, seen_losses=None):
    cmd = [perf, "script", "--ns", "--no-inline", "-i", data]
    if offsets:
        cmd.extend(["--hide-call-graph", "-F", "tid,time,ip,sym,symoff,dso"])
    else:
        cmd.extend(["-F", "tid,time,ip,sym,dso"])
    res = subprocess.run(cmd, env=perf_env(), capture_output=True, text=True, check=False)
    if res.returncode:
        raise RuntimeError(f"perf script failed:\n{res.stderr[-2000:]}")
    warn_lost(data, res.stderr, seen_losses)
    return parse(res.stdout)


def fp_spin_keys(mode, sampled):
    # Only the recorded IP determines eligibility. A missing caller or an
    # empty replay chain must never exclude an otherwise eligible sample.
    keys = []
    skipped = 0
    for key, chain in sampled.items():
        if len(chain) != 1:
            raise ValueError(f"{mode}: expected one sample IP for {key}")
        name, binary, _ = chain[0]
        symbol, _, suffix = name.partition("+")
        if symbol != "spin":
            continue
        size, live = spin_fp_ranges(binary)
        offset = int(suffix, 16) if re.fullmatch(r"0x[0-9a-f]+", suffix) else -1
        if not 0 <= offset < size:
            raise ValueError(f"{mode}: invalid spin offset in {name}")
        if any(offset in interval for interval in live):
            keys.append(key)
        else:
            skipped += 1
    if skipped:
        print(f"{mode}: excluded {skipped} spin sample(s) outside the live frame-pointer range")
    return keys


def check_callers(mode, sampled, chains):
    expected = SCENARIOS["c_shlib"]
    if sampled.keys() != chains.keys() or count_unparsed(sampled) or any(len(c) != 1 for c in sampled.values()):
        raise ValueError(f"{mode}: missing, extra or unparsed sample IPs")
    if count := count_unparsed(chains):
        raise ValueError(f"{mode}: {count} <unparsed> frame(s)")
    if mode in ("fp", "fp,defer"):
        keys = fp_spin_keys(mode, sampled)
    else:
        keys = [key for key, chain in sampled.items() if chain[0][0] == expected[0]]
    if not check_scenario("c_shlib", mode, chains, keys, expected):
        raise ValueError(f"{mode}: incomplete shared-library chain")


def report(perf, prefix, scenario=None):
    if not Path(f"{prefix}.complete").is_file():
        raise ValueError(f"{prefix}: incomplete recording set, record all three modes again")
    print(f"{Path(prefix).name:<22} {'samples':>8} {'depth':>8} {'caller':>9} {'root':>9} {'deferred':>9}")
    seen_losses = set()
    for mode in ("dwarf", "fp", "fp,defer"):
        losses_before = len(seen_losses)
        data = f"{prefix}.{mode}.data"
        # Guard against replaying an ordinary FP recording as a deferred one.
        attrs = subprocess.check_output([perf, "evlist", "-v", "-i", data], env=perf_env(), text=True)
        actual = recorded_mode(attrs)
        if actual != mode:
            raise ValueError(f"{data}: expected {mode}, perf evlist -v shows {actual}")
        count = deferred_records(perf, data)
        check_deferred(mode, count)
        if scenario:
            if mode == "dwarf":
                sampled, _ = perf_script(perf, data, no_inline=True, seen_losses=seen_losses)
            else:
                sampled = read_samples(perf, data, offsets=True, seen_losses=seen_losses)
        styles = STYLES if scenario and mode == "dwarf" else (None,)
        for style in styles:
            if style:
                chains, _ = perf_script(perf, data, style, no_inline=True, seen_losses=seen_losses)
            else:
                chains = read_samples(perf, data, seen_losses=seen_losses)
            label = f"{mode}/{style}" if style else mode
            if unparsed := count_unparsed(chains):
                raise ValueError(f"{data} ({label}): {unparsed} <unparsed> frame(s)")
            if scenario:
                check_callers(label, sampled, chains)
            try:
                n, depth, callers, roots = summarize(chains)
            except ValueError as err:
                raise ValueError(f"{data}: {err}") from err
            print(f"  {label:<20} {n:8} {depth:8.2f} {callers:8.1f}% {roots:8.1f}% {count:9}")
        if len(seen_losses) > losses_before:
            raise ValueError(f"{data}: perf reported lost samples or chunks during replay")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("--scenario", choices=["c_shlib"])
    parser.add_argument("prefix", help="common path before .dwarf.data, .fp.data and .fp,defer.data")
    args = parser.parse_args()
    try:
        report(args.perf, args.prefix, args.scenario)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))
