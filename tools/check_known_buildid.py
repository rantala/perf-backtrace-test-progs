#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Compare perf inject IDs from disk and --known-build-ids, then replay from cache."""

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from check_cases import function_ranges
from compare import SCENARIOS, STYLES, check_scenario, count_unparsed, perf_script

DEFAULT_BINARIES = ("bin/frame-lld-near", "bin/frame-lld-id32")


def require_unwinders(perf):
    features = subprocess.check_output([perf, "version", "--build-options"], text=True)
    for backend in ("libunwind", "libdw-dwarf-unwind"):
        if not re.search(rf"^\s*{backend}:\s*\[\s*on\s*\]", features, re.M):
            raise ValueError(f"{perf}: replay requires {backend} in perf version --build-options")


def read_build_id(exe):
    notes = subprocess.check_output(["readelf", "-n", str(exe)], text=True)
    match = re.search(r"Build ID: ([0-9a-f]{32,})\b", notes)
    if not match or len(match[1]) % 2 != 0:
        raise ValueError(f"{exe}: expected an even-length GNU build ID of at least 16 bytes")
    return match[1]


def recorded_id(output, exe):
    # With no build ID perf prints only the padded, absolute pathname.
    ids = [line[:-len(exe)].strip() for line in output.splitlines() if line.endswith(" " + exe)]
    if len(ids) != 1:
        raise ValueError(f"{exe}: expected one buildid-list entry, found {len(ids)}")
    return ids[0]


def recorded_ips(samples):
    if not samples or count_unparsed(samples) or any(len(chain) != 1 for chain in samples.values()):
        raise ValueError("expected one parsed recorded user IP per sample")
    return {key: chain[0][2] for key, chain in samples.items()}


def run_one(perf, directory, source_bin, index=0):
    source_path = Path(source_bin)
    label_prefix = source_path.name
    sub = directory / f"{index:02d}-{label_prefix}"
    sub.mkdir(parents=True, exist_ok=True)
    exe = sub / "workload"
    shutil.copy2(source_path, exe)
    start, end = function_ranges(exe)["spin"]
    bid = read_build_id(exe)
    raw = sub / "raw.data"
    cache = sub / "cache"
    cached = cache / ".build-id" / bid[:2] / bid[2:]
    cached.parent.mkdir(parents=True)
    subprocess.run([
        os.getenv("RECORD_PERF", perf), "record", "-q", "--all-user", "--no-buildid",
        "--no-buildid-cache", "--no-buildid-mmap", "-e", os.getenv("EVENT", "cpu-clock:u"),
        "-F", os.getenv("FREQ", "997"), "--call-graph", "dwarf," + os.getenv("STACK", "65528"),
        "-o", raw, "--", exe,
    ], check=True)

    def get_id(data):
        output = subprocess.check_output([perf, "buildid-list", "-i", data], text=True)
        return recorded_id(output, str(exe))

    # buildid-list can read the live executable even for a recording without IDs.
    hidden = sub / "hidden"
    exe.rename(hidden)
    if get_id(raw):
        raise ValueError(f"{label_prefix}: recording already contains a workload build ID")
    seen_losses = set()
    original = recorded_ips(perf_script(perf, raw, keep_ip=True, buildid_dir=cache, seen_losses=seen_losses)[0])
    keys = [key for key, ip in original.items() if start <= ip < end]
    hidden.rename(exe)
    disk = sub / "disk.data"
    subprocess.run([perf, "inject", "--buildid-all", "-i", raw, "-o", disk], check=True)
    exe.rename(cached)
    known = sub / "known.data"
    # The inline list splits paths on commas. File input takes one pair per line.
    subprocess.run([perf, "inject", "--buildid-all", "--known-build-ids", "file:///dev/stdin",
                    "-i", raw, "-o", known], input=f"{bid} {exe}\n", text=True, check=True)

    ok = True
    for data in (disk, known):
        name = f"{label_prefix}/{data.name}"
        actual = get_id(data)
        if actual != bid:
            print(f"{name}: expected build ID {bid}, got {actual!r}")
            ok = False
        sampled, _ = perf_script(perf, data, keep_ip=True, buildid_dir=cache, seen_losses=seen_losses)
        if recorded_ips(sampled) != original:
            raise ValueError(f"{name}: injection changed sample keys or recorded IPs")
        for style in STYLES:
            chains, _ = perf_script(perf, data, style, buildid_dir=cache, seen_losses=seen_losses)
            if count := count_unparsed(chains):
                print(f"{name} {style}: {count} <unparsed> frame(s)")
                ok = False
            if chains.keys() != original.keys():
                raise ValueError(f"{name} {style}: sample keys changed during replay")
            ok &= check_scenario(name, style, chains, keys, SCENARIOS["frame_lld"], exact=True)
    if seen_losses:
        print(f"{label_prefix}: perf reported lost samples or chunks during replay")
        ok = False
    return ok


def run(perf, directory, binaries=DEFAULT_BINARIES):
    ok = True
    for index, binary in enumerate(binaries):
        ok &= run_one(perf, directory, binary, index)
    return ok


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--binary",
        action="append",
        dest="binaries",
        help="ELF binary to test (may be repeated; default: frame-lld-near and frame-lld-id32)",
    )
    args = ap.parse_args(argv)
    if not args.binaries:
        args.binaries = list(DEFAULT_BINARIES)
    return args


def resolve_cli_argv(argv, cwd):
    """Resolve explicit relative --binary paths against cwd before changing directory."""
    resolved = []
    it = iter(argv)
    for token in it:
        if token == "--binary":
            try:
                value = next(it)
            except StopIteration:
                resolved.append(token)
                break
            path = Path(value)
            resolved.extend([token, str((Path(cwd) / path).resolve()) if not path.is_absolute() else value])
        elif token.startswith("--binary="):
            value = token.split("=", 1)[1]
            path = Path(value)
            resolved.append(f"--binary={(Path(cwd) / path).resolve()}" if not path.is_absolute() else token)
        else:
            resolved.append(token)
    return resolved


def main(argv=None):
    args = parse_args(argv)
    perf = os.getenv("PERF", "perf")
    require_unwinders(perf)
    root = Path(os.getenv("DATA", "data")).resolve()
    root.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="known-buildid.", dir=root))
    os.environ["HOME"] = str(directory)
    try:
        return run(perf, directory, args.binaries)
    finally:
        if os.getenv("KEEP_DATA") == "1":
            print(f"Recording directory: {directory}")
        else:
            shutil.rmtree(directory)


if __name__ == "__main__":
    cli_argv = resolve_cli_argv(sys.argv[1:], Path.cwd())
    os.chdir(Path(__file__).resolve().parents[1])
    os.environ.update(PERF_CONFIG=os.devnull, DEBUGINFOD_URLS="", LC_ALL="C")
    try:
        sys.exit(0 if main(cli_argv) else 1)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))
