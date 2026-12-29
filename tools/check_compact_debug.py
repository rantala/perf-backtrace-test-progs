#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Compare inline callers and source lines across mold --compact-debug variants."""

import argparse
import contextlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from check_addr2line import has_landmarks, parse_styles_arg, run_style
from check_cases import function_ranges
from check_dwp import recorded_build_id
from compare import (
    LANDMARK_SCENARIOS,
    STYLES,
    UNPARSED,
    check_scenario,
    count_unparsed,
    perf_script,
)

VARIANTS = ("control", "compact", "split", "compact-split")
EXPECTED_CHAIN = LANDMARK_SCENARIOS["compact_debug"]
NONINLINE_CHAIN = ("compact_leaf", "compact_v4_caller", "main")
CALLER_FRAMES = EXPECTED_CHAIN[1:]
EXPECTED_LINE_RANGES = {
    "compact_leaf": ("main.c", 24, 32),
    "compact_v4_inner": ("inline_chain.h", 11, 11),
    "compact_v4_outer": ("unit_v4.c", 12, 12),
    "compact_v4_caller": ("unit_v4.c", 17, 17),
    "compact_main_inner": ("main.c", 36, 36),
    "compact_main_outer": ("main.c", 41, 41),
    "main": ("main.c", 73, 73),
}
EXPECTED_FILES = {sym: fname for sym, (fname, _, _) in EXPECTED_LINE_RANGES.items()}
SRCLINE_PARTS_RE = re.compile(r"^([^:]+):([1-9]\d*)((?:\s+\([^)]+\))*)$")


def tool_env():
    return dict(os.environ, LC_ALL="C", PERF_CONFIG=os.devnull, DEBUGINFOD_URLS="")


def read_build_id(binary):
    out = subprocess.check_output(["readelf", "-n", str(binary)], env=tool_env(), text=True)
    match = re.search(r"Build ID: ([0-9a-f]+)", out)
    if not match:
        raise ValueError(f"{binary}: missing GNU build ID")
    return match[1]


def verify_compact_artifacts(bin_dir):
    bin_dir = Path(bin_dir)
    ids = {}
    for variant in VARIANTS:
        exe = bin_dir / f"compact-mold-{variant}"
        if not exe.is_file():
            raise ValueError(f"{exe}: missing executable")
        dbg = Path(f"{exe}.dbg")
        is_split = variant in ("split", "compact-split")
        if dbg.is_file() != is_split:
            raise ValueError(f"{dbg}: expected exists={is_split}")
        bid = read_build_id(exe)
        if bid in ids.values():
            raise ValueError(f"{exe}: duplicate build ID {bid}")
        ids[variant] = bid
    return ids


def leaf_range(binary):
    path = Path(binary)
    ranges = function_ranges(path)
    if "compact_leaf" not in ranges:
        dbg = Path(f"{path}.dbg")
        if dbg.is_file():
            ranges = function_ranges(dbg)
    if "compact_leaf" not in ranges:
        raise ValueError(f"{path}: missing compact_leaf symbol range")
    return ranges["compact_leaf"]


def normalize_srcline(srcline):
    match = SRCLINE_PARTS_RE.match(srcline.strip())
    if not match:
        return None
    path, line, suffix = match.groups()
    return f"{os.path.basename(path)}:{line}{suffix}"


def srcline_line(srcline):
    if srcline is None:
        return None
    match = SRCLINE_PARTS_RE.match(srcline)
    return int(match[2]) if match else None


def srcline_in_range(srcline, fname, lo, hi):
    if srcline is None or not srcline.startswith(f"{fname}:"):
        return False
    ln = srcline_line(srcline)
    return ln is not None and lo <= ln <= hi


def extract_frame_srclines(chain):
    found = {}
    for sym, _dso, srcline in chain:
        if sym in EXPECTED_FILES and sym not in found:
            found[sym] = normalize_srcline(srcline)
    return found


def select_keys_by_ip(sampled, ip_range):
    lo, hi = ip_range
    return sorted(
        key for key, chain in sampled.items() if chain and lo <= chain[0][2] < hi
    )


def check_unwinder_parity(variant, style, sampled, chains, keys):
    if count := count_unparsed(sampled):
        print(f"compact-mold-{variant} {style}: {count} <unparsed> sample IP(s)")
        return False
    if count := count_unparsed(chains):
        print(f"compact-mold-{variant} {style}: {count} <unparsed> frame(s)")
        return False
    missing = len(sampled.keys() - chains.keys())
    extra = len(chains.keys() - sampled.keys())
    if missing or extra:
        print(f"compact-mold-{variant} {style}: {missing} missing and {extra} extra sample(s)")
        return False
    if not keys:
        print(f"compact-mold-{variant} {style}: no samples in compact_leaf IP range")
        return False
    return check_scenario(
        f"compact-mold-{variant}", style, chains, keys, NONINLINE_CHAIN,
        leaf=NONINLINE_CHAIN[0],
    )


def check_variant_base(variant, style, sampled, parsed, keys):
    label = f"compact-mold-{variant}"
    if count := count_unparsed(sampled):
        print(f"{label} addr2line.style={style}: {count} <unparsed> sample IP(s)")
        return False
    if not keys:
        print(f"{label} addr2line.style={style}: no samples in compact_leaf IP range")
        return False
    unparsed = sum(sym == UNPARSED for chain in parsed.values() for sym, _dso, _src in chain)
    if unparsed:
        print(f"{label} addr2line.style={style}: {unparsed} <unparsed> frame(s)")
        return False
    missing = [key for key in keys if key not in parsed]
    extra = sorted(parsed.keys() - sampled.keys())
    if missing:
        print(f"{label} addr2line.style={style}: missing {len(missing)} sample(s)")
        return False
    if extra:
        print(f"{label} addr2line.style={style}: {len(extra)} extra sample(s)")
        return False
    return True


def check_compact_group(style, sampled_map, parsed_map, keys_map, leaf_starts=None):
    """Require compact, split, and compact-split to match control inline lines."""
    if not check_variant_base("control", style, sampled_map["control"], parsed_map["control"], keys_map["control"]):
        for variant in VARIANTS[1:]:
            print(f"compact-mold-{variant} addr2line.style={style}: control failed; comparison untested")
        return False

    def leaf_offset(variant, key):
        base = 0 if leaf_starts is None else leaf_starts[variant]
        return sampled_map[variant][key][0][2] - base

    ctrl_keys = keys_map["control"]
    ctrl_lm = 0
    ctrl_sl = 0
    want_leaf_by_off = {}
    leaf_conflict = None
    canonical_callers = {}
    conflict = None
    ctrl_example = None
    for key in ctrl_keys:
        chain = parsed_map["control"][key]
        if has_landmarks(chain, EXPECTED_CHAIN):
            ctrl_lm += 1
        locs = extract_frame_srclines(chain)
        valid = all(
            srcline_in_range(locs.get(sym), *spec)
            for sym, spec in EXPECTED_LINE_RANGES.items()
        )
        if valid:
            off = leaf_offset("control", key)
            leaf_loc = locs["compact_leaf"]
            if off in want_leaf_by_off and want_leaf_by_off[off] != leaf_loc and leaf_conflict is None:
                leaf_conflict = (off, want_leaf_by_off[off], leaf_loc)
            else:
                want_leaf_by_off[off] = leaf_loc
            caller_tuple = tuple(locs[sym] for sym in CALLER_FRAMES)
            if "locs" not in canonical_callers:
                canonical_callers["locs"] = caller_tuple
            elif canonical_callers["locs"] != caller_tuple and conflict is None:
                conflict = (canonical_callers["locs"], caller_tuple)
            ctrl_sl += 1
        elif ctrl_example is None:
            ctrl_example = locs

    print(
        f"compact-mold-control addr2line.style={style}: "
        f"landmarks {ctrl_lm}/{len(ctrl_keys)}, srclines {ctrl_sl}/{len(ctrl_keys)}"
    )
    if ctrl_example is not None:
        print(f"  unexpected control srclines: {ctrl_example}")
    if leaf_conflict is not None:
        print(
            f"  inconsistent control leaf srclines at +{leaf_conflict[0]:#x}: "
            f"{leaf_conflict[1]!r} vs {leaf_conflict[2]!r}"
        )
    if conflict is not None:
        print(f"  inconsistent control caller srclines: {conflict[0]} vs {conflict[1]}")

    ctrl_ok = (
        ctrl_lm == len(ctrl_keys)
        and ctrl_sl == len(ctrl_keys)
        and leaf_conflict is None
        and conflict is None
        and "locs" in canonical_callers
        and bool(want_leaf_by_off)
    )
    want_callers = canonical_callers.get("locs")
    if not ctrl_ok:
        for variant in VARIANTS[1:]:
            print(f"compact-mold-{variant} addr2line.style={style}: control failed; comparison untested")
        return False

    leaf_file, leaf_min, leaf_max = EXPECTED_LINE_RANGES["compact_leaf"]

    ok = True
    for variant in VARIANTS[1:]:
        if not check_variant_base(variant, style, sampled_map[variant], parsed_map[variant], keys_map[variant]):
            ok = False
            continue
        keys = keys_map[variant]
        shared_samples = 0
        seen_unshared = {}
        var_leaf_conflict = None
        lm = 0
        sl = 0
        example = None
        for key in keys:
            chain = parsed_map[variant][key]
            if has_landmarks(chain, EXPECTED_CHAIN):
                lm += 1
            locs = extract_frame_srclines(chain)
            off = leaf_offset(variant, key)
            leaf_loc = locs.get("compact_leaf")
            caller_tuple = tuple(locs.get(sym) for sym in CALLER_FRAMES)
            if off in want_leaf_by_off:
                shared_samples += 1
                leaf_ok = leaf_loc == want_leaf_by_off[off]
            else:
                leaf_valid = srcline_in_range(leaf_loc, leaf_file, leaf_min, leaf_max)
                if leaf_valid and off in seen_unshared and seen_unshared[off] != leaf_loc:
                    leaf_ok = False
                    if var_leaf_conflict is None:
                        var_leaf_conflict = (off, seen_unshared[off], leaf_loc)
                else:
                    leaf_ok = leaf_valid
                    if leaf_valid:
                        seen_unshared[off] = leaf_loc
            if leaf_ok and caller_tuple == want_callers:
                sl += 1
            elif example is None:
                example = (off, want_leaf_by_off.get(off), leaf_loc, caller_tuple)
        print(
            f"compact-mold-{variant} addr2line.style={style}: "
            f"landmarks {lm}/{len(keys)}, srclines {sl}/{len(keys)}"
        )
        if shared_samples == 0:
            print("  no overlapping compact_leaf offsets with control")
            ok = False
        if var_leaf_conflict is not None:
            print(
                f"  inconsistent leaf srclines at +{var_leaf_conflict[0]:#x}: "
                f"{var_leaf_conflict[1]!r} vs {var_leaf_conflict[2]!r}"
            )
        if example is not None:
            ex_off, ex_want, ex_got, ex_callers = example
            want_desc = repr(ex_want) if ex_want is not None else f"{EXPECTED_FILES['compact_leaf']}:[{leaf_min}..{leaf_max}]"
            print(f"  expected leaf srcline at +{ex_off:#x}: {want_desc}")
            print(f"  expected caller srclines: {want_callers}")
            print(f"  observed srclines: leaf={ex_got!r}, callers={ex_callers!r}")
        if lm != len(keys) or sl != len(keys) or var_leaf_conflict is not None:
            ok = False
    return ok


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("--unwind-style", choices=STYLES, default="libdw")
    parser.add_argument("--styles", default="libdw,llvm,addr2line")
    parser.add_argument("--buildid-dir")
    parser.add_argument("--check-binaries", metavar="BIN_DIR", help="verify compact-mold-* artifacts offline")
    parser.add_argument("recordings", nargs="*", help="control, compact, split, compact-split perf.data files")
    args = parser.parse_args(argv)
    if args.check_binaries:
        if args.recordings:
            parser.error("--check-binaries does not take recording arguments")
        try:
            verify_compact_artifacts(args.check_binaries)
        except (OSError, ValueError, subprocess.CalledProcessError) as err:
            sys.exit(str(err))
        return 0
    if len(args.recordings) != len(VARIANTS):
        parser.error("expected 4 recordings in order: control, compact, split, compact-split")
    resolved = [Path(p).resolve() for p in args.recordings]
    if len(set(resolved)) != len(VARIANTS):
        parser.error("all four recordings must be distinct files")
    try:
        styles = parse_styles_arg(args.styles)
    except ValueError as err:
        parser.error(str(err))

    data_map = dict(zip(VARIANTS, args.recordings))
    seen_losses = set()
    ok = True
    cache_ctx = (
        contextlib.nullcontext(args.buildid_dir)
        if args.buildid_dir is not None
        else tempfile.TemporaryDirectory(prefix="compact-buildid.")
    )
    try:
        with cache_ctx as buildid_dir:
            sampled_map = {}
            keys_map = {}
            leaf_ranges = {}
            bids = {}
            dsos = {}
            for variant in VARIANTS:
                sampled, _ = perf_script(
                    args.perf, data_map[variant], keep_ip=True,
                    buildid_dir=buildid_dir, seen_losses=seen_losses,
                )
                sampled_map[variant] = sampled
                # Derive leaf IP range from the recorded DSO (or its .dbg sidecar).
                dso_set = {chain[0][1] for chain in sampled.values() if chain and chain[0][1].endswith(f"compact-mold-{variant}")}
                if len(dso_set) != 1:
                    raise ValueError(
                        f"compact-mold-{variant}: expected one recorded executable DSO, got {sorted(dso_set)}"
                    )
                dso = next(iter(dso_set))
                dsos[variant] = dso
                bids[variant] = recorded_build_id(args.perf, data_map[variant], dso)
                if Path(dso).is_file():
                    disk_bid = read_build_id(dso)
                    if bids[variant] != disk_bid:
                        raise ValueError(
                            f"compact-mold-{variant}: recorded build ID {bids[variant]} != disk {disk_bid}"
                        )
                leaf_ranges[variant] = leaf_range(dso)
                keys_map[variant] = select_keys_by_ip(sampled, leaf_ranges[variant])
            if len(set(bids.values())) != len(VARIANTS):
                raise ValueError(f"expected distinct recorded build IDs, got {bids}")
            if len(set(dsos.values())) != len(VARIANTS):
                raise ValueError(f"expected distinct recorded DSOs, got {dsos}")

            # Non-inline DWARF unwinder check across both libunwind and libdw.
            for unwind_style in STYLES:
                for variant in VARIANTS:
                    chains, _ = perf_script(
                        args.perf, data_map[variant], unwind_style,
                        no_inline=True, buildid_dir=buildid_dir, seen_losses=seen_losses,
                    )
                    ok &= check_unwinder_parity(variant, unwind_style, sampled_map[variant], chains, keys_map[variant])

            leaf_starts = {v: leaf_ranges[v][0] for v in VARIANTS}
            for a2l_style in styles:
                parsed_map = {
                    variant: run_style(
                        args.perf, data_map[variant], args.unwind_style, a2l_style,
                        buildid_dir=buildid_dir, seen_losses=seen_losses,
                    )
                    for variant in VARIANTS
                }
                ok &= check_compact_group(a2l_style, sampled_map, parsed_map, keys_map, leaf_starts=leaf_starts)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))
    if seen_losses:
        print("compact-debug: recording reported lost samples")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
