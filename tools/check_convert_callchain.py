#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Verify perf inject --convert-callchain parity with direct DWARF replay."""

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from compare import (
    STYLES,
    check_unwind_stderr,
    count_unparsed,
    fmt,
    parse,
    perf_script,
    warn_lost,
)


def perf_env():
    return dict(os.environ, LC_ALL="C", PERF_CONFIG=os.devnull, DEBUGINFOD_URLS="")


def perf_cmd(perf, buildid_dir, *rest):
    cmd = [perf]
    if buildid_dir:
        cmd.extend(["--buildid-dir", str(buildid_dir)])
    cmd.extend(rest)
    return cmd


def check_converted_attrs(attrs):
    """Return an error message if converted event attrs are invalid, else None."""
    sample_lines = [line for line in attrs.splitlines() if "sample_type:" in line]
    if not sample_lines:
        return "missing sample_type in perf evlist -v output"
    for line in sample_lines:
        match = re.search(r"sample_type:\s*([^,]+)", line)
        if not match:
            return f"cannot parse sample_type from {line!r}"
        fields = {token.strip() for token in match.group(1).split("|")}
        if "CALLCHAIN" not in fields:
            return f"converted sample_type lacks CALLCHAIN: {match.group(1)}"
        for forbidden in ("REGS_USER", "STACK_USER"):
            if forbidden in fields:
                return f"converted sample_type retained {forbidden}: {match.group(1)}"
    return None


def describe(chain):
    if chain is None:
        return "<missing sample>"
    return " < ".join(map(fmt, chain)) or "<empty>"


def compare_chains(name, style, direct, converted, examples=3):
    if not direct:
        print(f"{name} {style}: no recorded samples in direct replay")
        return False
    ok = True
    for label, samples in (("direct", direct), ("converted", converted)):
        if count := count_unparsed(samples):
            print(f"{name} {style} ({label}): {count} <unparsed> frame(s)")
            ok = False
    keys = sorted(direct.keys() | converted.keys())
    matched = 0
    empty_direct = 0
    unpaired = 0
    shown = 0
    for key in keys:
        in_direct = key in direct
        in_conv = key in converted
        if in_direct and not direct[key]:
            empty_direct += 1
            if not in_conv:
                unpaired += 1
            if shown < examples:
                shown += 1
                tid, stamp, occ = key
                print(f"  {name} {style}: empty direct chain for TID {tid} at {stamp}, occurrence {occ + 1}")
                print(f"    direct:    {describe(direct.get(key))}")
                print(f"    converted: {describe(converted.get(key))}")
            continue
        if in_direct and in_conv and direct[key] == converted[key]:
            matched += 1
            continue
        if not (in_direct and in_conv):
            unpaired += 1
        if shown < examples:
            shown += 1
            tid, stamp, occ = key
            print(f"  {name} {style}: TID {tid} at {stamp}, occurrence {occ + 1}")
            print(f"    direct:    {describe(direct.get(key))}")
            print(f"    converted: {describe(converted.get(key))}")
    print(f"{name} {style}: {matched}/{len(direct)} converted chains matched direct replay")
    if empty_direct:
        print(f"  {empty_direct} sample(s) had empty direct chains")
        ok = False
    if unpaired:
        print(f"  {unpaired} unpaired sample(s) between direct and converted replays")
        ok = False
    return ok and matched == len(direct)


def script_converted(perf, data, symfs=None, buildid_dir=None, seen_losses=None):
    cmd = perf_cmd(
        perf, buildid_dir, "script", "--ns", "--no-inline",
        "-i", str(data), "-F", "tid,time,ip,sym,dso",
    )
    if symfs:
        cmd.extend(["--symfs", symfs])
    res = subprocess.run(cmd, env=perf_env(), capture_output=True, text=True)
    if res.returncode:
        raise RuntimeError(f"perf script failed for {data}: {res.stderr[-1000:]}")
    warn_lost(str(data), res.stderr, seen_losses)
    return parse(res.stdout, keep_ip=True)


def check_recording(perf, inject_perf, data, symfs=None, buildid_dir=None, examples=3, seen_losses=None):
    name = Path(data).name.removesuffix(".data")
    ok = True
    with tempfile.TemporaryDirectory(prefix="perf-convert.") as tmp:
        for style in STYLES:
            out = Path(tmp) / f"{name}.{style}.converted.data"
            cmd = perf_cmd(
                inject_perf, buildid_dir, "inject", "--convert-callchain",
                f"--unwind-style={style}", "-i", str(data), "-o", str(out),
            )
            if symfs:
                cmd.extend(["--symfs", symfs])
            res = subprocess.run(cmd, env=perf_env(), capture_output=True, text=True)
            if res.returncode:
                print(f"{name} {style}: perf inject failed: {res.stderr[-1000:]}", file=sys.stderr)
                ok = False
                continue
            check_unwind_stderr(res.stderr, f"{name} perf inject ({style})")
            attrs_res = subprocess.run(
                perf_cmd(perf, buildid_dir, "evlist", "-v", "-i", str(out)),
                env=perf_env(), capture_output=True, text=True,
            )
            if attrs_res.returncode:
                print(f"{name} {style}: perf evlist failed: {attrs_res.stderr[-1000:]}", file=sys.stderr)
                ok = False
                continue
            err = check_converted_attrs(attrs_res.stdout)
            if err:
                print(f"{name} {style}: {err}")
                ok = False
                continue
            direct, _ = perf_script(
                perf, str(data), style, keep_ip=True, symfs=symfs, buildid_dir=buildid_dir,
                no_inline=True, seen_losses=seen_losses,
            )
            converted = script_converted(
                perf, out, symfs=symfs, buildid_dir=buildid_dir, seen_losses=seen_losses,
            )
            ok &= compare_chains(name, style, direct, converted, examples=examples)
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("--inject-perf", help="perf binary to run inject (default: --perf)")
    parser.add_argument("--symfs")
    parser.add_argument("--buildid-dir")
    parser.add_argument("--examples", type=int, default=3)
    parser.add_argument("data", nargs="+", help="DWARF perf.data recordings")
    args = parser.parse_args()
    inject_perf = args.inject_perf or args.perf
    seen_losses = set()
    ok = True
    try:
        for data in args.data:
            ok &= check_recording(
                args.perf, inject_perf, data, symfs=args.symfs,
                buildid_dir=args.buildid_dir, examples=args.examples,
                seen_losses=seen_losses,
            )
    except (OSError, ValueError, RuntimeError) as err:
        sys.exit(str(err))
    if seen_losses:
        print("convert-callchain: perf reported lost samples or chunks during replay")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
