#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Compare addr2line.style backends on cpp_inlines inline and srcline output."""

import argparse
import collections
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from compare import (
    FRAME_RE,
    HEAD_RE,
    LANDMARK_SCENARIOS,
    STYLES,
    UNPARSED,
    UNPARSED_RE,
    check_unwind_stderr,
    count_unparsed,
    perf_script,
    warn_lost,
)

EXPECTED_INLINES = LANDMARK_SCENARIOS["cpp_inlines"]
WORKLOAD_FRAMES = EXPECTED_INLINES[:-1]
VALID_A2L_STYLES = ("libdw", "llvm", "libbfd", "addr2line")
A2L_ERR_RE = re.compile(r"Unknown addr2line style:")
SRCLINE_RE = re.compile(r"^(?:[^\s:][^:]*:\d+(?:\s+\([^)]+\))*|\S+\[[0-9a-fA-F]+\])$")
WORKLOAD_SRCLINE_RE = re.compile(r"^inlines\.cpp:([1-9]\d*)(?:\s+\([^)]+\))*$")


def parse_srcline_script(text):
    """Parse perf script -F tid,time,ip,sym,dso,srcline output into (sym, dso, srcline) lists."""
    samples = {}
    occurrences = collections.Counter()
    frames = None
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        match = HEAD_RE.match(line)
        if match:
            key = match.groups()
            frames = []
            samples[(*key, occurrences[key])] = frames
            occurrences[key] += 1
            line = line[match.end():]
            if not line.strip():
                continue
        if not line.strip():
            frames = None
            continue
        if frames is None:
            continue
        match = FRAME_RE.match(line)
        if not match and UNPARSED_RE.match(line) and " (" in line:
            for end in range(index, len(lines)):
                tail = lines[end]
                if not tail.strip() or HEAD_RE.match(tail) or UNPARSED_RE.match(tail):
                    break
                if tail.endswith(")"):
                    match = FRAME_RE.match(line + "\n" + "\n".join(lines[index:end + 1]))
                    if match:
                        index = end + 1
                        break
        if match:
            _pc, sym, dso = match.groups()
            srcline = ""
            if index < len(lines):
                nxt = lines[index]
                if (
                    nxt.startswith((" ", "\t"))
                    and not HEAD_RE.match(nxt)
                    and not FRAME_RE.match(nxt)
                    and not UNPARSED_RE.match(nxt)
                    and SRCLINE_RE.match(nxt.strip())
                ):
                    srcline = nxt.strip()
                    index += 1
            frames.append((sym, dso, srcline))
            continue
        match = UNPARSED_RE.match(line)
        if match:
            # With -F ...,srcline, perf omits "(dso)" on inlined frames and prints
            # "<srcline> (inlined)" on the next line.
            if index < len(lines):
                nxt = lines[index]
                if (
                    nxt.strip().endswith(" (inlined)")
                    and not HEAD_RE.match(nxt)
                    and not UNPARSED_RE.match(nxt)
                ):
                    frames.append((match.group(2).strip(), "", nxt.strip()))
                    index += 1
                    continue
            frames.append((UNPARSED, match.group(2), ""))
    return samples


def has_landmarks(chain, expected):
    pos = 0
    for sym, _dso, _srcline in chain:
        if sym == expected[pos]:
            pos += 1
            if pos == len(expected):
                return True
    return False


def has_workload_srclines(chain, expected_frames):
    seen = {}
    for sym, _dso, srcline in chain:
        if sym in expected_frames and sym not in seen:
            seen[sym] = srcline
    return all(WORKLOAD_SRCLINE_RE.match(seen.get(sym, "")) is not None for sym in expected_frames)


def check_a2l_stderr(stderr, style):
    check_unwind_stderr(stderr, f"addr2line.style={style}")
    for line in stderr.splitlines():
        if A2L_ERR_RE.search(line):
            raise RuntimeError(f"addr2line.style={style}: {line.strip()}")


def parse_styles_arg(raw):
    styles = [s.strip() for s in raw.split(",") if s.strip()]
    if not styles:
        raise ValueError("--styles must name at least one addr2line backend")
    unknown = [s for s in styles if s not in VALID_A2L_STYLES]
    if unknown:
        raise ValueError(
            f"unknown addr2line style(s): {', '.join(unknown)} "
            f"(expected one of {', '.join(VALID_A2L_STYLES)})"
        )
    return styles


def check_style(name, style, sampled, parsed):
    if count := count_unparsed(sampled):
        print(f"{name} addr2line.style={style}: {count} <unparsed> sample IP(s)")
        return False
    leaf = EXPECTED_INLINES[0]
    keys = sorted(key for key, chain in sampled.items() if chain and chain[0][0] == leaf)
    if not keys:
        print(f"{name} addr2line.style={style}: no samples in {leaf}")
        return False
    unparsed = sum(
        sym == UNPARSED for chain in parsed.values() for sym, _dso, _src in chain
    )
    if unparsed:
        print(f"{name} addr2line.style={style}: {unparsed} <unparsed> frame(s)")
        return False
    extra = sorted(parsed.keys() - sampled.keys())
    lm_ok = 0
    sl_ok = 0
    missing = 0
    for key in keys:
        if key not in parsed:
            missing += 1
            continue
        chain = parsed[key]
        if has_landmarks(chain, EXPECTED_INLINES):
            lm_ok += 1
        if has_workload_srclines(chain, WORKLOAD_FRAMES):
            sl_ok += 1
    print(
        f"{name} addr2line.style={style}: "
        f"landmarks {lm_ok}/{len(keys)}, srclines {sl_ok}/{len(keys)}"
    )
    if missing:
        print(f"  missing {missing} sample(s) from output")
    if extra:
        print(f"  {len(extra)} extra sample(s) in output")
    return not missing and not extra and lm_ok == len(keys) and sl_ok == len(keys)


def run_style(perf, data, unwind_style, a2l_style, symfs=None, buildid_dir=None, seen_losses=None):
    with tempfile.NamedTemporaryFile("w", suffix=".perfconfig", delete=False) as cfg:
        cfg.write(f"[addr2line]\n\tstyle = {a2l_style}\n")
    try:
        cmd = [perf]
        if buildid_dir:
            cmd.extend(["--buildid-dir", str(buildid_dir)])
        cmd.extend([
            "script", "--ns", "--inline", f"--unwind-style={unwind_style}",
            "-i", str(data), "-F", "tid,time,ip,sym,dso,srcline",
        ])
        if symfs:
            cmd.extend(["--symfs", symfs])
        env = dict(os.environ, LC_ALL="C", PERF_CONFIG=cfg.name, DEBUGINFOD_URLS="")
        res = subprocess.run(cmd, env=env, capture_output=True, text=True)
    finally:
        os.unlink(cfg.name)
    if res.returncode:
        raise RuntimeError(f"perf script failed for addr2line.style={a2l_style}: {res.stderr[-1000:]}")
    check_a2l_stderr(res.stderr, a2l_style)
    warn_lost(str(data), res.stderr, seen_losses)
    return parse_srcline_script(res.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("--unwind-style", choices=STYLES, default="libdw")
    parser.add_argument("--styles", default="libdw,llvm,addr2line")
    parser.add_argument("--symfs")
    parser.add_argument("--buildid-dir")
    parser.add_argument("data", nargs="+", help="inlines-cpp perf.data recordings")
    args = parser.parse_args()
    try:
        styles = parse_styles_arg(args.styles)
    except ValueError as err:
        parser.error(str(err))
    seen_losses = set()
    ok = True
    try:
        for data in args.data:
            name = Path(data).name.removesuffix(".data")
            sampled, _ = perf_script(
                args.perf, data, symfs=args.symfs, buildid_dir=args.buildid_dir,
                seen_losses=seen_losses,
            )
            for a2l_style in styles:
                parsed = run_style(
                    args.perf, data, args.unwind_style, a2l_style,
                    symfs=args.symfs, buildid_dir=args.buildid_dir,
                    seen_losses=seen_losses,
                )
                ok &= check_style(name, a2l_style, sampled, parsed)
    except (OSError, ValueError, RuntimeError) as err:
        sys.exit(str(err))
    if seen_losses:
        print("addr2line: perf reported lost samples or chunks during replay")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
