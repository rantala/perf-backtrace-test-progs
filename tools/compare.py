#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Compare perf DWARF callchains unwound by libunwind and by libdw.

The same perf.data is reported twice, with unwind.style=libunwind and
unwind.style=libdw. Samples are paired by (tid, time, occurrence) and their
user space callchains are compared frame by frame, using the IP for unnamed
frames.
"""

import argparse
import collections
import os
import re
import subprocess
import sys
import tempfile
import time

FRAME_RE = re.compile(r"^\s+([0-9a-f]+) (.+) \(([^()]+(?: \(deleted\))?)\)$")
HEAD_RE = re.compile(r"^\s*(\d+)\s+([0-9.]+):")
V8_FRAME_RE = re.compile(r"^(?:\w+:)?[*~^]?(v8Spin|v8Inner|v8Outer)(?:\s|$)")
OCAML_FRAME_RE = re.compile(r"^(?:caml)?Workload(?:\.|__)([a-z_]+)(?:_\d+)?$")
KERNEL_START = 0xFFFF800000000000
# Outermost frames of a complete user space stack.
ROOT_RE = re.compile(
    r"^(_start|clone3?|__clone3?|start_thread|__start_context|"
    r"runtime\.goexit\S*|runtime\.rt0_go\S*|runtime\.mstart\S*)(\+0x[0-9a-f]+)?$"
)
STYLES = ("libunwind", "libdw")
SCENARIOS = {
    "signal_entry": (
        "spin",
        "cfi_signal_tramp",
        "sig_target_entry",
        "cfi_signal_caller",
        "main",
    ),
    "reg_ra": ("spin", "cfi_reg_ra", "main"),
}
OCAML_SCENARIOS = {
    "ocaml_effect": ("effect_body", "resume_effect", "scenario_effect"),
    "ocaml_callback": ("callback_body", "ocaml_call_back", "scenario_callback"),
}


def perf_script(perf, data, style):
    with tempfile.NamedTemporaryFile("w", suffix=".perfconfig", delete=False) as cfg:
        cfg.write(f"[unwind]\n\tstyle = {style}\n")
    env = dict(os.environ, PERF_CONFIG=cfg.name)
    cmd = [perf, "script", "--ns", "-i", data, "-F", "tid,time,ip,sym,dso"]
    try:
        # Run twice and time the second run, so that cold caches (page cache,
        # build-id cache) do not penalize whichever style happens to run first.
        for _ in range(2):
            start = time.monotonic()
            out = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
            elapsed = time.monotonic() - start
            if out.returncode:
                raise RuntimeError(f"perf script ({style}) failed:\n{out.stderr[-2000:]}")
    finally:
        os.unlink(cfg.name)
    return parse(out.stdout), elapsed


def parse(text):
    samples = {}
    occurrences = collections.Counter()
    frames = None
    for line in text.splitlines() + [""]:
        m = HEAD_RE.match(line)
        if m:
            key = m.groups()
            frames = []
            samples[(*key, occurrences[key])] = frames
            occurrences[key] += 1
            continue
        m = FRAME_RE.match(line)
        if m and frames is not None:
            pc, symbol, dso = m.groups()
            ip = int(pc, 16)
            if ip < KERNEL_START:
                unknown_ip = ip if symbol == "[unknown]" else None
                frames.append((symbol, os.path.basename(dso), unknown_ip))
            continue
        if not line.strip():
            frames = None
    return samples


def fmt(frame, show_dso=False):
    sym, dso, ip = frame
    if ip is not None:
        return f"{sym} {ip:#x} [{dso}]"
    return f"{sym} [{dso}]" if show_dso else sym


def complete(chain):
    return bool(chain) and ROOT_RE.match(chain[-1][0]) is not None


def classify(lu, dw):
    """Return (kind, depth) for a pair of chains, innermost frame first."""
    if lu == dw:
        return "same", None
    n = min(len(lu), len(dw))
    for i in range(n):
        if lu[i] != dw[i]:
            return "diverge", i
    return ("libunwind shorter" if len(lu) < len(dw) else "libdw shorter"), n


def check_scenario(name, style, samples, keys, expected):
    if not keys:
        print(f"{name} {style}: no samples in {expected[0]}")
        return False

    matched = 0
    example = None
    for key in keys:
        chain = samples.get(key, [])
        if tuple(frame[0] for frame in chain[: len(expected)]) == expected:
            matched += 1
        elif example is None:
            example = chain
    print(f"{name} {style}: {matched}/{len(keys)} chains matched")
    if example is not None:
        print(f"  expected: {' < '.join(expected)}")
        print(f"  observed: {' < '.join(map(fmt, example)) or '<empty>'}")
    return matched == len(keys)


def ocaml_function(frame):
    match = OCAML_FRAME_RE.match(frame[0])
    return match[1] if match else frame[0]


def report_ocaml(name, reports, landmarks):
    keys = {
        key
        for samples, _ in reports.values()
        for key, chain in samples.items()
        if chain and ocaml_function(chain[0]) == "ocaml_spin"
    }
    if not keys:
        print(f"{name}: no samples in ocaml_spin")
        return False

    print(f"{name}: {len(keys)} sample(s) in ocaml_spin")
    for style, (samples, _) in reports.items():
        reached = [0] * len(landmarks)
        for key in keys:
            chain = map(ocaml_function, samples.get(key, ()))
            if next(chain, None) != "ocaml_spin":
                continue
            for index, landmark in enumerate(landmarks):
                if landmark not in chain:
                    break
                reached[index] += 1
        counts = ", ".join(
            f"{landmark} {count}/{len(keys)}" for landmark, count in zip(landmarks, reached)
        )
        print(f"  {style}: {counts}")
    return True


def v8_function(frame):
    match = V8_FRAME_RE.match(frame[0])
    return match[1] if match and frame[1].startswith("jitted-") else None


def report_v8(raw, injected):
    # Identify the same hot samples in both files by their injected symbols.
    keys = {
        key
        for samples, _ in injected.values()
        for key, chain in samples.items()
        if chain and v8_function(chain[0]) == "v8Spin"
    }
    if not keys:
        print("V8: no samples in injected v8Spin")
        return False

    count = len(keys)
    print(f"V8: {count} sample(s) in v8Spin")
    paired = True
    expected = ("v8Spin", "v8Inner", "v8Outer")
    for style, (samples, _) in injected.items():
        raw_samples, _ = raw.get(style, ({}, 0))
        depths = [len(raw_samples[key]) for key in keys if key in raw_samples]
        mean = f"{sum(depths) / len(depths):.1f}" if depths else "n/a"
        inner = outer = 0
        for key in keys:
            names = tuple(map(v8_function, samples.get(key, [])[:3]))
            inner += names[:2] == expected[:2]
            outer += names == expected
        print(f"  {style}: raw depth {mean}, inner {inner}/{count}, outer {outer}/{count}")
        if len(depths) != count:
            print(f"    {count - len(depths)} sample(s) missing from the raw report")
            paired = False
    return paired


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--perf", default="perf")
    checks = ap.add_mutually_exclusive_group()
    checks.add_argument(
        "--scenario", choices=(*SCENARIOS, *OCAML_SCENARIOS), help="report scenario chains"
    )
    checks.add_argument("--v8", action="store_true", help="compare a raw and injected V8 profile")
    ap.add_argument(
        "--examples", type=int, default=1, help="example chains per pattern"
    )
    ap.add_argument(
        "--patterns", type=int, default=6, help="patterns to show per program"
    )
    ap.add_argument("data", nargs="+", help="perf.data files")
    args = ap.parse_args()
    if args.v8 and len(args.data) != 2:
        ap.error("--v8 requires two files in order: raw recording, injected recording")

    rows = []
    v8_reports = []
    checks_ok = True
    for data in args.data:
        name = os.path.basename(data).removesuffix(".data")
        reports = {}
        for style in STYLES:
            try:
                reports[style] = perf_script(args.perf, data, style)
            except RuntimeError as err:
                if not (args.scenario or args.v8):
                    sys.exit(str(err))
                print(f"{name}: {err}", file=sys.stderr)
                checks_ok = False
        if args.v8:
            v8_reports.append(reports)
        if args.scenario in SCENARIOS:
            expected = SCENARIOS[args.scenario]
            # Either backend can identify a sample whose other chain is empty.
            scenario_keys = sorted(
                {
                    key
                    for samples, _ in reports.values()
                    for key, chain in samples.items()
                    if chain and chain[0][0] == expected[0]
                }
            )
            for style, (samples, _) in reports.items():
                if not check_scenario(name, style, samples, scenario_keys, expected):
                    checks_ok = False
        if args.scenario in OCAML_SCENARIOS:
            if not report_ocaml(name, reports, OCAML_SCENARIOS[args.scenario]):
                checks_ok = False
        if len(reports) < len(STYLES):
            continue
        (lu_s, lu_t), (dw_s, dw_t) = reports.values()
        keys = sorted(set(lu_s) & set(dw_s))
        kinds = collections.Counter()
        patterns = collections.defaultdict(list)
        unknown = {s: 0 for s in STYLES}
        done = {s: 0 for s in STYLES}
        depth = {s: 0 for s in STYLES}
        for k in keys:
            lu, dw = lu_s[k], dw_s[k]
            for s, c in (("libunwind", lu), ("libdw", dw)):
                unknown[s] += sum(f[0] == "[unknown]" for f in c)
                done[s] += complete(c)
                depth[s] += len(c)
            kind, i = classify(lu, dw)
            kinds[kind] += 1
            if kind == "same":
                continue
            ctx = fmt(lu[i - 1]) if i else "<sample ip>"
            if kind == "diverge":
                same_sym = (
                    lu[i][0] == dw[i][0]
                    and lu[i][2] is None
                    and dw[i][2] is None
                )
                pat = (
                    f"after {ctx}: libunwind {fmt(lu[i], same_sym)}"
                    f" / libdw {fmt(dw[i], same_sym)}"
                )
            elif kind == "libunwind shorter":
                pat = f"after {ctx}: libunwind stops, libdw continues with {fmt(dw[i])}"
            else:
                pat = f"after {ctx}: libdw stops, libunwind continues with {fmt(lu[i])}"
            patterns[pat].append((lu, dw))
        n = len(keys) or 1
        rows.append(
            dict(
                name=name,
                n=len(keys),
                kinds=kinds,
                unknown=unknown,
                done=done,
                depth=depth,
                patterns=patterns,
                t=(lu_t, dw_t),
                unpaired=len(set(lu_s) ^ set(dw_s)),
            )
        )

    if args.v8 and not report_v8(*v8_reports):
        checks_ok = False
    if not rows:
        sys.exit(1)

    hdr = (
        f"{'program':26} {'samples':>7} {'same':>6} {'lu<dw':>6} {'dw<lu':>6} {'diverge':>7}"
        f" {'complete lu/dw':>15} {'[unknown] lu/dw':>16} {'avg depth lu/dw':>16}"
        f" {'script s lu/dw':>15}"
    )
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        n, k = r["n"] or 1, r["kinds"]

        def pct(v, n=n):
            return f"{100 * v / n:5.1f}%"

        print(
            f"{r['name']:26} {r['n']:7} {pct(k['same']):>6} {pct(k['libunwind shorter']):>6}"
            f" {pct(k['libdw shorter']):>6} {pct(k['diverge']):>7}"
            f" {pct(r['done']['libunwind']):>7}/{pct(r['done']['libdw']):>6}"
            f" {r['unknown']['libunwind']:>8}/{r['unknown']['libdw']:<7}"
            f" {r['depth']['libunwind'] / n:>8.1f}/{r['depth']['libdw'] / n:<7.1f}"
            f" {r['t'][0]:>7.2f}/{r['t'][1]:<7.2f}"
        )
    print(
        "\nlu<dw: libunwind chain is a strict prefix of the libdw one (libunwind stopped early)"
    )
    print(
        "complete: outermost frame is a stack root (_start, clone3, start_thread, runtime.goexit, ...)"
    )

    for r in rows:
        if not r["patterns"] and not r["unpaired"]:
            continue
        print(
            f"\n=== {r['name']}: {r['n'] - r['kinds']['same']} differing samples"
            + (f", {r['unpaired']} unpaired" if r["unpaired"] else "")
        )
        top = sorted(r["patterns"].items(), key=lambda kv: -len(kv[1]))[: args.patterns]
        for pat, ex in top:
            print(f"  {len(ex):5}x {pat}")
            for lu, dw in ex[: args.examples]:
                print(f"         libunwind: {' < '.join(map(fmt, lu)) or '<empty>'}")
                print(f"         libdw:     {' < '.join(map(fmt, dw)) or '<empty>'}")
    if not checks_ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
