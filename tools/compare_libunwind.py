#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Replay the same recordings with Rust and reference C libunwind."""

import argparse
import contextlib
import difflib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from compare import (
    EXACT_SCENARIOS,
    INLINE_SCENARIOS,
    LANDMARK_SCENARIOS,
    SCENARIOS,
    check_breakpoints,
    check_scenario,
    expected_chains,
    fmt,
    parse,
    report_landmarks,
    warn_lost,
)

ARCHES = ("x86_64", "x86", "arm", "aarch64", "riscv", "s390x", "loongarch64")


def run(cmd, env, *, measure=False, loss_data=None):
    if not measure:
        result = subprocess.run(cmd, env=env, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(
                f"{cmd[0]} exited with {result.returncode}: {result.stderr[-2000:]}"
            )
        if loss_data is not None:
            warn_lost(loss_data, result.stderr)
        return result.stdout, None

    start = time.monotonic()
    with (
        tempfile.TemporaryFile() as stdout_f,
        tempfile.TemporaryFile() as stderr_f,
    ):
        proc = subprocess.Popen(cmd, env=env, stdout=stdout_f, stderr=stderr_f)
        _, status, rusage = os.wait4(proc.pid, 0)
        elapsed = time.monotonic() - start
        stdout_f.seek(0)
        stderr_f.seek(0)
        stdout = stdout_f.read().decode("utf-8", errors="replace")
        stderr = stderr_f.read().decode("utf-8", errors="replace")
    rc = os.waitstatus_to_exitcode(status)
    proc.returncode = rc
    if rc:
        raise RuntimeError(f"{cmd[0]} exited with {rc}: {stderr[-2000:]}")
    metrics = {
        "wall_s": elapsed,
        "cpu_s": rusage.ru_utime + rusage.ru_stime,
        "rss_kib": rusage.ru_maxrss,
    }
    return stdout, metrics


def base_env(*, clear_ld_library_path=False):
    env = dict(os.environ, LC_ALL="C", PERF_CONFIG=os.devnull, DEBUGINFOD_URLS="")
    env.pop("LD_PRELOAD", None)
    if clear_ld_library_path:
        env.pop("LD_LIBRARY_PATH", None)
    return env


def library_env(perf, directory, *, arch=None, fallback_dir=None):
    # Check actual loader resolution, including RPATH and symlinks. A missing
    # library must not silently turn the comparison into a self-comparison.
    directory = directory.resolve(strict=True)
    env = base_env()
    paths = [str(directory)]
    if fallback_dir is not None:
        paths.append(str(fallback_dir.resolve(strict=True)))
    if env.get("LD_LIBRARY_PATH"):
        paths.append(env["LD_LIBRARY_PATH"])
    env["LD_LIBRARY_PATH"] = os.pathsep.join(paths)

    if arch:
        pattern = re.compile(
            rf"\s*(libunwind-{re.escape(arch)}\.so[.\d]*) => (.+) \(0x[0-9a-f]+\)$"
        )
    else:
        pattern = re.compile(
            r"\s*(libunwind(?:-\w+)?\.so[.\d]*) => (.+) \(0x[0-9a-f]+\)$"
        )

    loaded = {}
    ldd_out, _ = run(["ldd", perf], env)
    for line in ldd_out.splitlines():
        match = pattern.match(line)
        if match:
            name, path = match.groups()
            expected = directory / name
            if not expected.is_file() or not expected.samefile(path):
                raise ValueError(
                    f"{perf} resolves {name} to {path}, expected {expected}"
                )
            loaded[name] = expected
    if not loaded:
        detail = f"libunwind-{arch}" if arch else "a shared libunwind"
        raise ValueError(f"{perf} did not load {detail} from {directory}")
    return env, loaded


def perf_cmd(perf, buildid_dir, *rest):
    cmd = [perf]
    if buildid_dir is not None:
        cmd.extend(["--buildid-dir", str(buildid_dir)])
    cmd.extend(rest)
    return cmd


def replay(
    perf,
    data,
    env,
    symfs,
    label,
    *,
    style="libunwind",
    raw=False,
    measure=False,
    buildid_dir=None,
    inline=False,
):
    cmd = perf_cmd(perf, buildid_dir, "script", "--ns")
    if not inline:
        cmd.append("--no-inline")
    cmd.extend(["-i", data, "-F", "tid,time,ip,sym,dso"])
    if symfs:
        cmd.extend(["--symfs", symfs])
    cmd.append("--hide-call-graph" if raw else f"--unwind-style={style}")
    try:
        # The raw replay runs once per recording, before the timed runs.
        out, metrics = run(cmd, env, measure=measure, loss_data=data if raw else None)
        return parse(out, keep_ip=True, strict=True), metrics
    except (ValueError, RuntimeError) as err:
        raise RuntimeError(f"{label}: {err}") from err


def perf_report_text(perf, data, env, symfs, label, *, buildid_dir=None):
    cmd = perf_cmd(
        perf,
        buildid_dir,
        "report",
        "--unwind-style=libunwind",
        "--stdio",
        "--no-children",
        "-g",
        "graph,0.0,callee,function",
        "-i",
        data,
    )
    if symfs:
        cmd.extend(["--symfs", symfs])
    try:
        out, _ = run(cmd, env)
    except RuntimeError as err:
        raise RuntimeError(f"{label} report: {err}") from err
    return [line for line in out.splitlines() if not line.startswith("# (Tip:")]


def describe(chain):
    if chain is None:
        return "<missing sample>"
    return " < ".join(fmt(frame, show_dso=True) for frame in chain) or "<empty>"


def compare(
    data,
    raw,
    rust,
    ref,
    examples,
    *,
    libdw=None,
    allow_rust_libdw_matches=False,
    bench=None,
    require_callers=True,
):
    if not raw:
        raise ValueError("no recorded samples")
    mismatches = 0
    rust_matches_dw = 0
    ref_matches_dw = 0
    all_differ = 0
    disallowed = 0

    keys = raw.keys() | rust.keys() | ref.keys()
    if libdw is not None:
        keys.update(libdw)
    for key in sorted(keys):
        paired = key in raw and key in rust and key in ref and (libdw is None or key in libdw)
        if paired and rust[key] == ref[key]:
            continue
        mismatches += 1
        # A known C unwinder bug can explain a different chain, never a
        # missing sample. Only classify differences between paired chains.
        allowed = False
        tag = ""
        if not paired:
            tag = " [unpaired]"
        elif libdw is not None:
            if rust[key] == libdw[key]:
                rust_matches_dw += 1
                tag = " [Rust==libdw]"
                allowed = allow_rust_libdw_matches
            elif ref[key] == libdw[key]:
                ref_matches_dw += 1
                tag = " [C==libdw]"
            else:
                all_differ += 1
                tag = " [all differ]"
        if not allowed:
            disallowed += 1
        if mismatches <= examples:
            tid, timestamp, occurrence = key
            print(f"{data}: TID {tid} at {timestamp}, occurrence {occurrence + 1}{tag}")
            if key not in raw:
                print("  no corresponding raw sample")
            print(f"  Rust:  {describe(rust.get(key))}")
            print(f"  C:     {describe(ref.get(key))}")
            if libdw is not None:
                print(f"  libdw: {describe(libdw.get(key))}")

    rust_callers = sum(len(chain) > 1 for chain in rust.values())
    ref_callers = sum(len(chain) > 1 for chain in ref.values())
    summary = (
        f"{data}: {len(raw)} samples, {mismatches} mismatches, "
        f"samples with callers Rust/C {rust_callers}/{ref_callers}"
    )
    if libdw is not None:
        dw_callers = sum(len(chain) > 1 for chain in libdw.values())
        summary += (
            f" (libdw {dw_callers}; 3-way Rust==libdw {rust_matches_dw}, "
            f"C==libdw {ref_matches_dw}, all-differ {all_differ})"
        )
    print(summary)
    if bench:
        parts = [
            f"{label} {m['wall_s']:.3f}s wall / {m['cpu_s']:.3f}s cpu / {m['rss_kib']} KiB RSS"
            for label, m in bench.items()
            if m is not None
        ]
        if parts:
            print(f"  bench: {'; '.join(parts)}")
    # If C has no callers, every recovered Rust caller must have matched
    # libdw in an explicitly allowed difference above.
    allow_early_stop = allow_rust_libdw_matches and rust_matches_dw > 0 and not disallowed
    if require_callers and (not rust_callers or (not ref_callers and not allow_early_stop)):
        print(f"{data}: at least one replay recovered no callers", file=sys.stderr)
        return False
    return disallowed == 0


def check_recording_scenario(data, scenario, raw, rust, ref, libdw, *, allow_rust_libdw_matches):
    name = os.path.basename(data).removesuffix(".data")
    providers = [("Rust", rust), ("C", ref)]
    if libdw is not None:
        providers.append(("libdw", libdw))
    ok = check_breakpoints(name, scenario, raw)
    if scenario in SCENARIOS:
        chains = expected_chains(SCENARIOS[scenario])
        for expected in chains:
            keys = sorted(
                key for key, chain in raw.items() if chain and chain[0][0] == expected[0]
            )
            label = f"{name} {expected[0]}" if len(chains) > 1 else name
            for provider, samples in providers:
                passed = check_scenario(
                    label,
                    provider,
                    samples,
                    keys,
                    expected,
                    exact=scenario in EXACT_SCENARIOS,
                )
                if not passed and not (allow_rust_libdw_matches and provider == "C"):
                    ok = False
    elif scenario in LANDMARK_SCENARIOS:
        for expected in expected_chains(LANDMARK_SCENARIOS[scenario]):
            for provider, samples in providers:
                passed = report_landmarks(
                    name,
                    {provider: (samples, 0.0)},
                    raw,
                    expected,
                    required=not (allow_rust_libdw_matches and provider == "C"),
                )
                if not passed:
                    ok = False
    return ok


def compare_reports(data, rust_lines, ref_lines, examples):
    if rust_lines == ref_lines:
        print(f"{data}: perf report matches")
        return True
    diff = list(
        difflib.unified_diff(
            ref_lines,
            rust_lines,
            fromfile=f"{data} (C)",
            tofile=f"{data} (Rust)",
            lineterm="",
        )
    )
    limit = max(examples * 12, 20)
    print(f"{data}: perf report differs ({len(diff)} diff lines)")
    for line in diff[:limit]:
        print(f"  {line}")
    if len(diff) > limit:
        print(f"  ... ({len(diff) - limit} more diff lines)")
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--perf", default="perf", help="dynamically linked perf executable"
    )
    parser.add_argument(
        "--rust-lib", required=True, type=Path, help="Rust libunwind directory"
    )
    ref_group = parser.add_mutually_exclusive_group(required=True)
    ref_group.add_argument(
        "--ref-lib", type=Path, help="reference C libunwind directory"
    )
    ref_group.add_argument(
        "--reference-perf",
        help="separate reference perf executable (e.g. target-native or upstream perf)",
    )
    parser.add_argument(
        "--arch",
        choices=ARCHES,
        help="validate and swap only libunwind-<arch>.so* instead of all libunwind libraries",
    )
    parser.add_argument(
        "--symfs", help="root containing the recorded executables and libraries"
    )
    cache_group = parser.add_mutually_exclusive_group()
    cache_group.add_argument(
        "--buildid-dir",
        type=Path,
        help="explicit PERF_BUILDID_DIR to isolate build-ID lookup",
    )
    cache_group.add_argument(
        "--no-buildid-cache",
        action="store_true",
        help="replay with an empty temporary PERF_BUILDID_DIR",
    )
    parser.add_argument(
        "--with-libdw",
        action="store_true",
        help="also replay with libdw and classify Rust/C differences against it",
    )
    parser.add_argument(
        "--allow-rust-libdw-matches",
        action="store_true",
        help="accept Rust/C differences where Rust matches libdw (requires --with-libdw)",
    )
    parser.add_argument(
        "--scenario",
        choices=(*SCENARIOS, *LANDMARK_SCENARIOS),
        help="verify expected scenario chains on each replay",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="also compare perf report --stdio callgraph output",
    )
    parser.add_argument(
        "--bench",
        action="store_true",
        help="report wall time, CPU time, and peak RSS per replay",
    )
    parser.add_argument(
        "--examples", type=int, default=3, help="mismatches to show per recording"
    )
    parser.add_argument("data", nargs="+", help="perf.data recordings")
    args = parser.parse_args()

    if args.allow_rust_libdw_matches and not args.with_libdw:
        parser.error("--allow-rust-libdw-matches requires --with-libdw")
    # A scenario that expects only the leaf must not demand recovered callers.
    require_callers = not (
        args.scenario in EXACT_SCENARIOS
        and all(len(chain) == 1 for chain in expected_chains(SCENARIOS[args.scenario]))
    )
    inline = args.scenario in INLINE_SCENARIOS

    perf = shutil.which(args.perf)
    if not perf:
        parser.error(f"cannot find perf executable: {args.perf}")
    ref_perf = perf
    if args.reference_perf:
        ref_perf = shutil.which(args.reference_perf)
        if not ref_perf:
            parser.error(f"cannot find reference perf executable: {args.reference_perf}")

    with (
        tempfile.TemporaryDirectory(prefix="perf-buildid.")
        if args.no_buildid_cache
        else contextlib.nullcontext(args.buildid_dir)
    ) as buildid_dir:
        rust_env, rust_libs = library_env(perf, args.rust_lib, arch=args.arch)
        if args.ref_lib is not None:
            ref_env, ref_libs = library_env(
                perf,
                args.ref_lib,
                arch=args.arch,
                fallback_dir=args.rust_lib if args.arch else None,
            )
            if rust_libs.keys() != ref_libs.keys():
                raise ValueError(
                    "the two runs resolve different sets of libunwind libraries"
                )
            for name in rust_libs:
                if rust_libs[name].samefile(ref_libs[name]):
                    raise ValueError(f"both runs load the same {name}")
                print(f"{name}: Rust {rust_libs[name]}, C {ref_libs[name]}")
        else:
            ref_env = base_env(clear_ld_library_path=True)
            for name, path in rust_libs.items():
                print(f"{name}: Rust {path}, reference perf {ref_perf}")

        for label, exe, env in (
            ("perf", perf, rust_env),
            *(
                [("reference perf", ref_perf, ref_env)]
                if args.reference_perf
                else []
            ),
        ):
            features, _ = run([exe, "version", "--build-options"], env)
            if not re.search(r"^\s*libunwind:\s*\[\s*on\s*\]", features, re.M):
                raise ValueError(f"{label} ({exe}) was built without libunwind support")
            if (
                label == "perf"
                and args.with_libdw
                and not re.search(
                    r"^\s*libdw-dwarf-unwind:\s*\[\s*on\s*\]", features, re.M
                )
            ):
                raise ValueError(f"{exe} was built without libdw DWARF unwind support")

        ok = True
        for data in args.data:
            try:
                events, _ = run([perf, "evlist", "-v", "-i", data], rust_env)
                if not any(
                    "REGS_USER" in line and "STACK_USER" in line
                    for line in events.splitlines()
                ):
                    raise ValueError(
                        "no event with user registers and stack, record with --call-graph dwarf"
                    )
                raw, _ = replay(
                    perf,
                    data,
                    rust_env,
                    args.symfs,
                    "sample IPs",
                    raw=True,
                    buildid_dir=buildid_dir,
                    inline=inline,
                )
                rust, rust_bench = replay(
                    perf,
                    data,
                    rust_env,
                    args.symfs,
                    "Rust",
                    measure=args.bench,
                    buildid_dir=buildid_dir,
                    inline=inline,
                )
                ref, ref_bench = replay(
                    ref_perf,
                    data,
                    ref_env,
                    args.symfs,
                    "C",
                    measure=args.bench,
                    buildid_dir=buildid_dir,
                    inline=inline,
                )
                libdw = None
                dw_bench = None
                if args.with_libdw:
                    libdw, dw_bench = replay(
                        perf,
                        data,
                        rust_env,
                        args.symfs,
                        "libdw",
                        style="libdw",
                        measure=args.bench,
                        buildid_dir=buildid_dir,
                        inline=inline,
                    )
                bench = (
                    {"Rust": rust_bench, "C": ref_bench, "libdw": dw_bench}
                    if args.bench
                    else None
                )
                ok &= compare(
                    data,
                    raw,
                    rust,
                    ref,
                    args.examples,
                    libdw=libdw,
                    allow_rust_libdw_matches=args.allow_rust_libdw_matches,
                    bench=bench,
                    require_callers=require_callers,
                )
                if args.scenario:
                    ok &= check_recording_scenario(
                        data,
                        args.scenario,
                        raw,
                        rust,
                        ref,
                        libdw,
                        allow_rust_libdw_matches=args.allow_rust_libdw_matches,
                    )
                if args.report:
                    rust_rep = perf_report_text(
                        perf, data, rust_env, args.symfs, "Rust", buildid_dir=buildid_dir
                    )
                    ref_rep = perf_report_text(
                        ref_perf, data, ref_env, args.symfs, "C", buildid_dir=buildid_dir
                    )
                    ok &= compare_reports(data, rust_rep, ref_rep, args.examples)
            except (OSError, ValueError, RuntimeError) as err:
                print(f"{data}: {err}", file=sys.stderr)
                ok = False
        return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as err:
        sys.exit(str(err))
