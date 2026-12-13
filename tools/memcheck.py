#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Run perf script with each unwinder under a memory checker.

Either PERF is built with -fsanitize=address,undefined (default mode), or
it is run under valgrind memcheck (--valgrind). The reports are grouped by
kind and top stack frames, so that the same bug found in many runs is
listed once.

  tools/memcheck.py --perf /path/to/asan/perf data/*.data
  tools/memcheck.py --valgrind --perf /path/to/perf data-small/*.data
"""

import argparse
import collections
import concurrent.futures
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile

STYLES = ("libunwind", "libdw")

# Allocation and sanitizer runtime frames, skipped in the signature.
SKIP_FRAME = re.compile(
    r"^(__interceptor_|___interceptor_|__asan_|__ubsan_|__sanitizer_|__lsan_|"
    r"malloc$|calloc$|realloc$|free$|strdup$|strndup$|zalloc$|memcpy$|memset$|"
    r"__libc_|vg_replace_|operator new|operator delete)"
)
FRAMES = 4

# ASan/LSan/UBSan: "    #3 0x55d1 in func /path/file.c:12:3"
SAN_FRAME = re.compile(r"^\s+#\d+ 0x[0-9a-f]+ in (\S+)(?: (\S+))?")
SAN_ERROR = re.compile(r"ERROR: (?:AddressSanitizer|LeakSanitizer): ([\w-]+)")
SAN_LEAK = re.compile(r"^(Direct|Indirect) leak of (\d+) byte")
UBSAN_ERROR = re.compile(r"^(\S+:\d+:\d+): runtime error: (.*)")
# valgrind: "==12==    at 0x4C2: func (file.c:12)" / "by 0x...: func (in /lib/x.so)"
VG_FRAME = re.compile(r"^==\d+==\s+(?:at|by) 0x[0-9A-F]+: (.*?) \((.*)\)$")
VG_ERROR = re.compile(
    r"^==\d+== (Invalid (?:read|write|free).*|Conditional jump.*|"
    r"Use of uninitialised.*|Syscall param.*|Mismatched free.*|"
    r"Source and destination overlap.*|.*bytes in .* blocks are definitely lost.*)$"
)


def short(loc):
    return os.path.basename(loc.strip("()").split(":")[0]) if loc else ""


def signature(kind, frames):
    keep = [f for f in frames if not SKIP_FRAME.match(f[0])][:FRAMES]
    return kind, tuple(f"{fn} ({short(loc)})" for fn, loc in keep)


def parse_sanitizer(text):
    """Yield (kind, frames) for each ASan/LSan/UBSan report in text."""
    kind, frames = None, []
    for line in text.splitlines() + [""]:
        m = SAN_FRAME.match(line)
        if m and kind:
            frames.append((m.group(1), m.group(2) or ""))
            continue
        if kind and frames:
            yield kind, frames
            kind, frames = None, []
        m = SAN_ERROR.search(line)
        if m and m.group(1) != "detected":
            if kind:
                yield kind, frames
            kind, frames = m.group(1), []
            continue
        m = SAN_LEAK.match(line)
        if m:
            if kind:
                yield kind, frames
            kind, frames = f"{m.group(1).lower()} leak", []
            continue
        m = UBSAN_ERROR.match(line)
        if m:
            if kind:
                yield kind, frames
            kind = "ub: " + re.sub(r"0x[0-9a-f]+|-?\d+", "N", m.group(2))
            frames = []
    if kind:
        yield kind, frames


def parse_valgrind(text):
    kind, frames = None, []
    for line in text.splitlines() + [""]:
        m = VG_FRAME.match(line)
        if m and kind:
            frames.append((m.group(1), m.group(2)))
            continue
        if kind and frames:
            yield kind, frames
            kind, frames = None, []
        m = VG_ERROR.match(line)
        if m:
            kind = re.sub(
                r"[\d,]+ \([\d,]+ direct, [\d,]+ indirect\) |[\d,]+ ", "", m.group(1)
            )
            kind = re.sub(r" in loss record.*", "", kind)


def run_one(perf, data, style, logdir, valgrind, libunwind_dir=None, symfs=None):
    name = f"{os.path.basename(data).removesuffix('.data')}.{style}"
    with tempfile.NamedTemporaryFile("w", suffix=".perfconfig", delete=False) as cfg:
        cfg.write(f"[unwind]\n\tstyle = {style}\n")
    env = dict(os.environ, PERF_CONFIG=cfg.name, DEBUGINFOD_URLS="")
    if libunwind_dir and style == "libunwind":
        prev = env.get("LD_LIBRARY_PATH")
        env["LD_LIBRARY_PATH"] = (
            os.pathsep.join((libunwind_dir, prev)) if prev else libunwind_dir
        )
    cmd = [perf, "script"]
    if symfs:
        cmd.extend(["--symfs", symfs])
    cmd.extend(["-i", data, "-F", "tid,time,ip,sym,dso"])
    if valgrind:
        cmd = [
            "valgrind",
            "--error-exitcode=99",
            "--leak-check=full",
            "--show-leak-kinds=definite",
            "--errors-for-leak-kinds=definite",
            "--num-callers=40",
            f"--log-file={logdir}/{name}.vg.%p",
        ] + cmd
    else:
        # With both sanitizers, reports may end up in either log or on stderr.
        log = f"log_path={logdir}/{name}.san"
        for var, opts in (
            ("ASAN_OPTIONS", f"{log}:detect_leaks=1"),
            ("UBSAN_OPTIONS", f"{log}:print_stacktrace=1"),
        ):
            prev = env.get(var)
            env[var] = f"{prev}:{opts}" if prev else opts
    try:
        out = subprocess.run(
            cmd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
    finally:
        os.unlink(cfg.name)
    with open(f"{logdir}/{name}.stderr.0", "w") as f:
        f.write(out.stderr)
    return name, out.returncode, out.stderr[-500:]


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--perf", default="perf")
    ap.add_argument(
        "--libunwind-dir",
        help="directory prepended to LD_LIBRARY_PATH for libunwind runs",
    )
    ap.add_argument("--symfs", help="root containing recorded binaries and libraries")
    ap.add_argument("--valgrind", action="store_true", help="run perf under valgrind")
    ap.add_argument(
        "--logdir", help="keep each run's logs in a fresh subdirectory here"
    )
    ap.add_argument("-j", type=int, default=os.cpu_count(), help="parallel runs")
    ap.add_argument("--examples", type=int, default=3, help="runs listed per report")
    ap.add_argument("data", nargs="+", help="perf.data files")
    args = ap.parse_args()

    libunwind_dir = None
    if args.libunwind_dir:
        libunwind_dir = os.path.realpath(args.libunwind_dir)
        if not os.path.isdir(libunwind_dir):
            ap.error(f"libunwind directory not found: {args.libunwind_dir}")
        if not glob.glob(os.path.join(libunwind_dir, "libunwind*.so*")):
            ap.error(f"no libunwind*.so* found in: {args.libunwind_dir}")
    if args.logdir:
        os.makedirs(args.logdir, exist_ok=True)
    logdir = tempfile.mkdtemp(prefix="perf-memcheck.", dir=args.logdir)
    jobs = [(d, s) for d in args.data for s in STYLES]
    failed = []
    with concurrent.futures.ThreadPoolExecutor(args.j) as ex:
        futs = [
            ex.submit(
                run_one,
                args.perf,
                d,
                s,
                logdir,
                args.valgrind,
                libunwind_dir,
                args.symfs,
            )
            for d, s in jobs
        ]
        for f in concurrent.futures.as_completed(futs):
            name, rc, err = f.result()
            print(f"{name}: exit {rc}", file=sys.stderr)
            if rc:
                failed.append((name, rc, err))

    reports = collections.defaultdict(list)
    for path in sorted(glob.glob(f"{logdir}/*")):
        run = os.path.basename(path).rsplit(".", 2)[0]
        with open(path, errors="replace") as f:
            text = f.read()
        parse = parse_valgrind if ".vg." in path else parse_sanitizer
        for kind, frames in parse(text):
            reports[signature(kind, frames)].append(run)

    print(
        f"{len(jobs)} runs, {len(failed)} with a non-zero exit, "
        f"{len(reports)} distinct reports, logs in {logdir}\n"
    )
    for (kind, frames), runs in sorted(reports.items(), key=lambda kv: -len(kv[1])):
        uniq = sorted(set(runs))
        print(f"{len(runs):6}x in {len(uniq)} runs: {kind}")
        for fr in frames:
            print(f"           {fr}")
        print(f"         e.g. {', '.join(uniq[: args.examples])}")
    for name, rc, err in sorted(failed):
        if not any(name in rs for rs in reports.values()):
            print(f"\n{name}: exit {rc} without a report:\n{err}")
    if not args.logdir and not reports and not failed:
        shutil.rmtree(logdir)
    if reports or failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
