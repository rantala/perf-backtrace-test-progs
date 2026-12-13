#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Replay the same recordings with Rust and reference C libunwind."""

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from compare import fmt, parse


def run(cmd, env):
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(
            f"{cmd[0]} exited with {result.returncode}: {result.stderr[-2000:]}"
        )
    return result.stdout


def library_env(perf, directory):
    # Check actual loader resolution, including RPATH and symlinks. A missing
    # library must not silently turn the comparison into a self-comparison.
    directory = directory.resolve(strict=True)
    env = dict(os.environ, LC_ALL="C", PERF_CONFIG=os.devnull, DEBUGINFOD_URLS="")
    env.pop("LD_PRELOAD", None)
    paths = (str(directory), env.get("LD_LIBRARY_PATH"))
    env["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, paths))
    loaded = {}
    for line in run(["ldd", perf], env).splitlines():
        match = re.match(
            r"\s*(libunwind(?:-\w+)?\.so[.\d]*) => (.+) \(0x[0-9a-f]+\)$", line
        )
        if match:
            name, path = match.groups()
            expected = directory / name
            if not expected.is_file() or not expected.samefile(path):
                raise ValueError(
                    f"{perf} resolves {name} to {path}, expected {expected}"
                )
            loaded[name] = expected
    if not loaded:
        raise ValueError(f"{perf} did not load a shared libunwind from {directory}")
    return env, loaded


def replay(perf, data, env, symfs, label, *, raw=False):
    cmd = [
        perf,
        "script",
        "--ns",
        "--no-inline",
        "-i",
        data,
        "-F",
        "tid,time,ip,sym,dso",
    ]
    if symfs:
        cmd.extend(["--symfs", symfs])
    cmd.append("--hide-call-graph" if raw else "--unwind-style=libunwind")
    try:
        return parse(run(cmd, env), keep_ip=True, strict=True)
    except (ValueError, RuntimeError) as err:
        raise RuntimeError(f"{label}: {err}") from err


def describe(chain):
    if chain is None:
        return "<missing sample>"
    return " < ".join(fmt(frame, show_dso=True) for frame in chain) or "<empty>"


def compare(data, raw, rust, ref, examples):
    if not raw:
        raise ValueError("no recorded samples")
    mismatches = 0
    for key in sorted(raw.keys() | rust.keys() | ref.keys()):
        if key in raw and key in rust and key in ref and rust[key] == ref[key]:
            continue
        mismatches += 1
        if mismatches <= examples:
            tid, timestamp, occurrence = key
            print(f"{data}: TID {tid} at {timestamp}, occurrence {occurrence + 1}")
            if key not in raw:
                print("  no corresponding raw sample")
            print(f"  Rust: {describe(rust.get(key))}")
            print(f"  C:    {describe(ref.get(key))}")
    rust_callers = sum(len(chain) > 1 for chain in rust.values())
    ref_callers = sum(len(chain) > 1 for chain in ref.values())
    print(
        f"{data}: {len(raw)} samples, {mismatches} mismatches, "
        f"samples with callers Rust/C {rust_callers}/{ref_callers}"
    )
    if not rust_callers or not ref_callers:
        print(f"{data}: at least one replay recovered no callers", file=sys.stderr)
        return False
    return mismatches == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--perf", default="perf", help="dynamically linked perf executable"
    )
    parser.add_argument(
        "--rust-lib", required=True, type=Path, help="Rust libunwind directory"
    )
    parser.add_argument(
        "--ref-lib", required=True, type=Path, help="reference C libunwind directory"
    )
    parser.add_argument(
        "--symfs", help="root containing the recorded executables and libraries"
    )
    parser.add_argument(
        "--examples", type=int, default=3, help="mismatches to show per recording"
    )
    parser.add_argument("data", nargs="+", help="perf.data recordings")
    args = parser.parse_args()
    perf = shutil.which(args.perf)
    if not perf:
        parser.error(f"cannot find perf executable: {args.perf}")
    rust_env, rust_libs = library_env(perf, args.rust_lib)
    ref_env, ref_libs = library_env(perf, args.ref_lib)
    features = run([perf, "version", "--build-options"], ref_env)
    if not re.search(r"^\s*libunwind:\s*\[\s*on\s*\]", features, re.M):
        raise ValueError(f"{perf} was built without libunwind support")
    if rust_libs.keys() != ref_libs.keys():
        raise ValueError("the two runs resolve different sets of libunwind libraries")
    for name in rust_libs:
        if rust_libs[name].samefile(ref_libs[name]):
            raise ValueError(f"both runs load the same {name}")
        print(f"{name}: Rust {rust_libs[name]}, C {ref_libs[name]}")

    ok = True
    for data in args.data:
        try:
            events = run([perf, "evlist", "-v", "-i", data], ref_env)
            if not any(
                "REGS_USER" in line and "STACK_USER" in line
                for line in events.splitlines()
            ):
                raise ValueError(
                    "no event with user registers and stack, record with --call-graph dwarf"
                )
            raw = replay(perf, data, ref_env, args.symfs, "sample IPs", raw=True)
            rust = replay(perf, data, rust_env, args.symfs, "Rust")
            ref = replay(perf, data, ref_env, args.symfs, "C")
            ok &= compare(data, raw, rust, ref, args.examples)
        except (OSError, ValueError, RuntimeError) as err:
            print(f"{data}: {err}", file=sys.stderr)
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as err:
        sys.exit(str(err))
