#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Compare mixed GCC/Clang .dwp inline source locations against loose .dwo files."""

import argparse
import contextlib
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from check_addr2line import (
    has_landmarks,
    parse_styles_arg,
    run_style,
)
from compare import LANDMARK_SCENARIOS, STYLES, UNPARSED, count_unparsed, perf_script

EXPECTED_DWP = LANDMARK_SCENARIOS["dwp_mixed"]
EXPECTED_LINE_RANGES = {
    "dwp_leaf": ("gcc_unit.c", 11, 18),
    "dwp_inline_inner": ("clang_inline.h", 15, 15),
    "dwp_inline_outer": ("clang_inline.h", 21, 21),
    "dwp_clang_caller": ("clang_unit.c", 23, 23),
}
EXPECTED_FILES = {sym: fname for sym, (fname, _, _) in EXPECTED_LINE_RANGES.items()}
CLANG_FRAMES = ("dwp_inline_inner", "dwp_inline_outer", "dwp_clang_caller")
SRCLINE_PARTS_RE = re.compile(r"^([^:]+):([1-9]\d*)((?:\s+\([^)]+\))*)$")
SYMOFF_RE = re.compile(r"^(.+)\+0x([0-9a-fA-F]+)$")
MMAP2_BUILDID_RE = re.compile(
    r"PERF_RECORD_MMAP2\s+\S+:\s+\[[^\]]*<([0-9a-fA-F]+)>[^\]]*\]:\s+\S+\s+(.+)$"
)


def parse_symfs(symfs):
    """Parse perf --symfs root and optional layout ('hierarchy' or 'flat')."""
    if not symfs:
        raise ValueError("empty --symfs value")
    if "," in symfs:
        root, layout = symfs.rsplit(",", 1)
        if not layout:
            layout = "hierarchy"
    else:
        root, layout = symfs, "hierarchy"
    if not root or layout not in ("hierarchy", "flat"):
        raise ValueError(f"unsupported --symfs layout: {symfs!r}")
    return Path(root), layout


def resolve_symfs_path(symfs, dso):
    """Map an absolute recorded DSO or DWO path inside a --symfs directory."""
    root, layout = parse_symfs(symfs)
    if layout == "flat":
        return root / os.path.basename(dso)
    return root / dso.lstrip("/")


def leaf_symbol_and_offset(frame):
    """Return (symbol, offset_or_ip) from a perf script frame with optional symoff."""
    sym, _dso, ip = frame
    match = SYMOFF_RE.match(sym)
    if match:
        return match[1], int(match[2], 16)
    return sym, ip


def tool_env():
    return dict(os.environ, LC_ALL="C", PERF_CONFIG=os.devnull, DEBUGINFOD_URLS="")


def read_build_id(binary):
    out = subprocess.check_output(["readelf", "-n", str(binary)], env=tool_env(), text=True)
    match = re.search(r"Build ID: ([0-9a-f]+)", out)
    if not match:
        raise ValueError(f"{binary}: missing GNU build ID")
    return match[1]


def dwo_paths(binary):
    # Limit depth so readelf inspects only the skeleton CUs instead of
    # re-emitting DW_AT_GNU_dwo_name from loaded loose .dwo files.
    info = subprocess.check_output(
        ["readelf", "--debug-dump=info", "--dwarf-depth=1", "-N", str(binary)],
        env=tool_env(), text=True,
    )
    paths = {}
    comp_dir = None
    dwo_name = None
    in_debug_info = False
    in_cu = False

    def flush():
        if dwo_name is None:
            return
        if dwo_name.startswith("/"):
            p = Path(dwo_name)
        elif comp_dir is not None:
            p = Path(comp_dir) / dwo_name
        else:
            raise ValueError(f"{binary}: relative dwo_name {dwo_name!r} missing DW_AT_comp_dir")
        paths[p.resolve()] = True

    for line in info.splitlines():
        if line.startswith("Contents of the "):
            if in_cu:
                flush()
                in_cu = False
            in_debug_info = re.match(r"^Contents of the \.debug_info section[:\s]", line) is not None
            continue
        if not in_debug_info:
            continue
        if "Compilation Unit @" in line or re.match(r"^\s*<0><[0-9a-fA-F]+>:", line):
            if in_cu:
                flush()
            comp_dir = None
            dwo_name = None
            in_cu = True
            continue
        if not in_cu:
            continue
        m_dir = re.search(r"DW_AT_comp_dir\s*:.*:\s*(.+)$", line)
        if m_dir:
            comp_dir = m_dir[1].strip()
        m_name = re.search(r"DW_AT_(?:GNU_)?dwo_name\s*:.*:\s*(.+)$", line)
        if m_name:
            dwo_name = m_name[1].strip()
    if in_cu:
        flush()
    return list(paths)


def verify_dwp_artifacts(dwp_bin, loose_bin, *, symfs=None, expected_ids=None):
    """Verify packaged vs loose split-DWARF binaries and their .dwp/.dwo files."""
    dwp_bin = Path(dwp_bin)
    loose_bin = Path(loose_bin)
    for binary in (dwp_bin, loose_bin):
        if not binary.is_file():
            raise ValueError(f"{binary}: missing executable")
    dwp_pkg = Path(f"{dwp_bin}.dwp")
    if not dwp_pkg.is_file():
        raise ValueError(f"{dwp_pkg}: missing .dwp package")
    loose_pkg = Path(f"{loose_bin}.dwp")
    if loose_pkg.exists():
        raise ValueError(f"{loose_pkg}: unexpected .dwp for loose control")
    pkg_secs = subprocess.check_output(["readelf", "-WS", str(dwp_pkg)], env=tool_env(), text=True)
    if ".debug_cu_index" not in pkg_secs or ".debug_line.dwo" not in pkg_secs:
        raise ValueError(
            f"{dwp_pkg}: invalid .dwp package (missing .debug_cu_index or .debug_line.dwo)"
        )
    dwp_id = read_build_id(dwp_bin)
    loose_id = read_build_id(loose_bin)
    if dwp_id == loose_id:
        raise ValueError(f"{dwp_bin}: expected distinct build IDs, both {dwp_id}")
    if expected_ids is not None and (dwp_id, loose_id) != expected_ids:
        raise ValueError(
            f"{dwp_bin}: artifact build IDs {(dwp_id, loose_id)} != recorded {expected_ids}"
        )
    pkg_dwos = dwo_paths(dwp_bin)
    if len(pkg_dwos) != 2:
        raise ValueError(f"{dwp_bin}: expected 2 removed .dwo files, got {pkg_dwos}")
    for p in pkg_dwos:
        candidates = [p]
        if symfs:
            candidates.append(resolve_symfs_path(symfs, str(p)))
        for cand in candidates:
            if cand.exists():
                raise ValueError(f"{dwp_bin}: packaged binary still has loose .dwo file {cand}")
    loose_dwos = dwo_paths(loose_bin)
    if len(loose_dwos) != 2:
        raise ValueError(f"{loose_bin}: expected 2 existing .dwo files, got {loose_dwos}")
    resolved_loose = []
    for p in loose_dwos:
        if symfs:
            cand = resolve_symfs_path(symfs, str(p))
            chosen = cand if cand.is_file() else p
        else:
            chosen = p
        if not chosen.is_file():
            raise ValueError(f"{loose_bin}: missing loose .dwo file {chosen}")
        resolved_loose.append(chosen)
    loose_has_line = [
        ".debug_line.dwo" in subprocess.check_output(
            ["readelf", "-WS", str(p)], env=tool_env(), text=True,
        )
        for p in resolved_loose
    ]
    if sorted(loose_has_line) != [False, True]:
        raise ValueError(
            f"{loose_bin}: expected one .dwo with .debug_line.dwo and one without, got {loose_has_line}"
        )
    return dwp_id, loose_id


def recorded_build_id(perf, data, dso):
    """Return a build ID strictly from recorded perf.data metadata (never live disk)."""
    cmd = [perf, "script", "-D", "-i", str(data)]
    mmap_ids = set()
    with tempfile.TemporaryFile() as stderr_f:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=stderr_f, env=tool_env()) as proc:
            for raw_line in proc.stdout:
                if b"PERF_RECORD_MMAP2" not in raw_line:
                    continue
                match = MMAP2_BUILDID_RE.search(raw_line.decode("utf-8", errors="replace").rstrip("\r\n"))
                if match and match[2].strip() == dso:
                    mmap_ids.add(match[1].lower())
        if proc.returncode:
            stderr_f.seek(0)
            err_text = stderr_f.read().decode("utf-8", errors="replace")[-2000:]
            raise RuntimeError(f"perf script -D failed ({proc.returncode}):\n{err_text}")
    if mmap_ids:
        if len(mmap_ids) != 1:
            raise ValueError(f"{data}: expected one MMAP2 build ID for {dso}, found {sorted(mmap_ids)}")
        return next(iter(mmap_ids))

    header = subprocess.check_output(
        [perf, "report", "--header-only", "-I", "-i", str(data)], env=tool_env(), text=True,
    )
    if re.search(r"^# missing features:.*\bBUILD_ID\b", header, re.M):
        raise ValueError(f"{data}: no recorded build ID for {dso}")

    out = subprocess.check_output(
        [perf, "buildid-list", "-i", str(data)], env=tool_env(), text=True,
    )
    ids = [line[:-len(dso)].strip() for line in out.splitlines() if line.endswith(" " + dso)]
    if len(ids) != 1 or not ids[0]:
        raise ValueError(f"{data}: expected one build ID for {dso}, found {ids!r}")
    return ids[0]


def normalize_srcline(srcline):
    """Return 'basename:line[ (tag)...]' for a positive source location, else None."""
    match = SRCLINE_PARTS_RE.match(srcline.strip())
    if not match:
        return None
    path, line, suffix = match.groups()
    return f"{os.path.basename(path)}:{line}{suffix}"


def srcline_line(srcline):
    """Return the positive integer line number from a normalized srcline, else None."""
    if srcline is None:
        return None
    match = SRCLINE_PARTS_RE.match(srcline)
    return int(match[2]) if match else None


def srcline_in_range(srcline, fname, lo, hi):
    """Return True if normalized srcline matches fname and lies within [lo, hi]."""
    if srcline is None or not srcline.startswith(f"{fname}:"):
        return False
    ln = srcline_line(srcline)
    return ln is not None and lo <= ln <= hi


def extract_frame_srclines(chain):
    """Return {sym: normalized_srcline} for the first occurrence of each workload frame."""
    found = {}
    for sym, _dso, srcline in chain:
        if sym in EXPECTED_FILES and sym not in found:
            found[sym] = normalize_srcline(srcline)
    return found


def check_recording_base(label, style, sampled, parsed):
    """Validate qualifying samples, unparsed frames, pairing, and landmark order."""
    leaf = EXPECTED_DWP[0]
    if count := count_unparsed(sampled):
        print(f"{label} addr2line.style={style}: {count} <unparsed> sample IP(s)")
        return None
    keys = sorted(
        key for key, chain in sampled.items()
        if chain and leaf_symbol_and_offset(chain[0])[0] == leaf
    )
    if not keys:
        print(f"{label} addr2line.style={style}: no samples in {leaf}")
        return None
    if any(leaf_symbol_and_offset(sampled[key][0])[1] is None for key in keys):
        print(f"{label} addr2line.style={style}: missing leaf offset or IP")
        return None
    unparsed = sum(sym == UNPARSED for chain in parsed.values() for sym, _dso, _src in chain)
    if unparsed:
        print(f"{label} addr2line.style={style}: {unparsed} <unparsed> frame(s)")
        return None
    missing = [key for key in keys if key not in parsed]
    extra = sorted(parsed.keys() - sampled.keys())
    if missing:
        print(f"{label} addr2line.style={style}: missing {len(missing)} sample(s)")
        return None
    if extra:
        print(f"{label} addr2line.style={style}: {len(extra)} extra sample(s)")
        return None
    return keys


def check_dwp_pair(style, loose_sampled, loose_parsed, dwp_sampled, dwp_parsed):
    """Require .dwp inline files and lines to match the loose .dwo control exactly."""
    loose_keys = check_recording_base("dwp-mixed-loose", style, loose_sampled, loose_parsed)
    dwp_keys = check_recording_base("dwp-mixed", style, dwp_sampled, dwp_parsed)
    if loose_keys is None or dwp_keys is None:
        return False

    loose_dsos = {loose_sampled[key][0][1] for key in loose_keys}
    dwp_dsos = {dwp_sampled[key][0][1] for key in dwp_keys}
    if len(loose_dsos) != 1 or len(dwp_dsos) != 1 or loose_dsos == dwp_dsos:
        print(
            f"dwp-mixed addr2line.style={style}: expected distinct single DSOs, "
            f"got loose={sorted(loose_dsos)} dwp={sorted(dwp_dsos)}"
        )
        return False

    loose_lm = 0
    loose_sl = 0
    want_leaf_by_off = {}
    leaf_conflict = None
    canonical_clang = {}
    canonical_conflict = None
    loose_example = None
    for key in loose_keys:
        chain = loose_parsed[key]
        if has_landmarks(chain, EXPECTED_DWP):
            loose_lm += 1
        locs = extract_frame_srclines(chain)
        valid = all(
            srcline_in_range(locs.get(sym), *spec)
            for sym, spec in EXPECTED_LINE_RANGES.items()
        )
        if valid:
            _, off = leaf_symbol_and_offset(loose_sampled[key][0])
            leaf_loc = locs["dwp_leaf"]
            if off in want_leaf_by_off and want_leaf_by_off[off] != leaf_loc and leaf_conflict is None:
                leaf_conflict = (off, want_leaf_by_off[off], leaf_loc)
            else:
                want_leaf_by_off[off] = leaf_loc
            clang_tuple = tuple(locs[sym] for sym in CLANG_FRAMES)
            if not canonical_clang:
                canonical_clang["locs"] = clang_tuple
            elif canonical_clang["locs"] != clang_tuple and canonical_conflict is None:
                canonical_conflict = (canonical_clang["locs"], clang_tuple)
            loose_sl += 1
        elif loose_example is None:
            loose_example = locs

    print(
        f"dwp-mixed-loose addr2line.style={style}: "
        f"landmarks {loose_lm}/{len(loose_keys)}, srclines {loose_sl}/{len(loose_keys)}"
    )
    if loose_example is not None:
        print(f"  unexpected loose srclines: {loose_example}")
    if leaf_conflict is not None:
        print(
            f"  inconsistent loose leaf srclines at +{leaf_conflict[0]:#x}: "
            f"{leaf_conflict[1]!r} vs {leaf_conflict[2]!r}"
        )
    if canonical_conflict is not None:
        print(f"  inconsistent loose Clang srclines: {canonical_conflict[0]} vs {canonical_conflict[1]}")

    ok = (
        loose_lm == len(loose_keys)
        and loose_sl == len(loose_keys)
        and leaf_conflict is None
        and canonical_conflict is None
        and "locs" in canonical_clang
        and bool(want_leaf_by_off)
    )
    want_clang = canonical_clang.get("locs")
    leaf_file, leaf_min, leaf_max = EXPECTED_LINE_RANGES["dwp_leaf"]

    dwp_lm = 0
    dwp_sl = 0
    shared_samples = 0
    seen_unshared = {}
    dwp_leaf_conflict = None
    dwp_example = None
    for key in dwp_keys:
        chain = dwp_parsed[key]
        if has_landmarks(chain, EXPECTED_DWP):
            dwp_lm += 1
        locs = extract_frame_srclines(chain)
        _, off = leaf_symbol_and_offset(dwp_sampled[key][0])
        leaf_loc = locs.get("dwp_leaf")
        clang_tuple = tuple(locs.get(sym) for sym in CLANG_FRAMES)
        if off in want_leaf_by_off:
            shared_samples += 1
            leaf_ok = leaf_loc == want_leaf_by_off[off]
        else:
            leaf_valid = srcline_in_range(leaf_loc, leaf_file, leaf_min, leaf_max)
            if leaf_valid and off in seen_unshared and seen_unshared[off] != leaf_loc:
                leaf_ok = False
                if dwp_leaf_conflict is None:
                    dwp_leaf_conflict = (off, seen_unshared[off], leaf_loc)
            else:
                leaf_ok = leaf_valid
                if leaf_valid:
                    seen_unshared[off] = leaf_loc
        if leaf_ok and want_clang is not None and clang_tuple == want_clang:
            dwp_sl += 1
        elif dwp_example is None:
            dwp_example = (off, want_leaf_by_off.get(off), leaf_loc, clang_tuple)

    print(
        f"dwp-mixed addr2line.style={style}: "
        f"landmarks {dwp_lm}/{len(dwp_keys)}, srclines {dwp_sl}/{len(dwp_keys)}"
    )
    if not ok:
        print(f"dwp-mixed addr2line.style={style}: loose control failed; package comparison untested")
    elif shared_samples == 0:
        print("  no overlapping dwp_leaf offsets with loose control")
    if dwp_leaf_conflict is not None:
        print(
            f"  inconsistent dwp leaf srclines at +{dwp_leaf_conflict[0]:#x}: "
            f"{dwp_leaf_conflict[1]!r} vs {dwp_leaf_conflict[2]!r}"
        )
    if dwp_example is not None:
        ex_off, ex_want, ex_got, ex_clang = dwp_example
        want_desc = repr(ex_want) if ex_want is not None else f"{leaf_file}:[{leaf_min}..{leaf_max}]"
        print(f"  expected leaf srcline at +{ex_off:#x}: {want_desc}")
        print(f"  expected Clang srclines: {want_clang}")
        print(f"  observed dwp srclines: leaf={ex_got!r}, clang={ex_clang!r}")

    return (
        ok
        and shared_samples > 0
        and dwp_leaf_conflict is None
        and dwp_lm == len(dwp_keys)
        and dwp_sl == len(dwp_keys)
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("--unwind-style", choices=STYLES, default="libdw")
    parser.add_argument("--styles", default="libdw,llvm,addr2line")
    parser.add_argument("--symfs")
    parser.add_argument("--buildid-dir")
    parser.add_argument(
        "--check-binaries",
        nargs=2,
        metavar=("DWP_BIN", "LOOSE_BIN"),
        help="verify packaged and loose split-DWARF binaries offline",
    )
    parser.add_argument("dwp_data", nargs="?", help="dwp-mixed perf.data recording")
    parser.add_argument("loose_data", nargs="?", help="dwp-mixed-loose perf.data recording")
    args = parser.parse_args()
    if args.check_binaries:
        if args.dwp_data is not None or args.loose_data is not None:
            parser.error("--check-binaries does not take perf.data arguments")
        try:
            verify_dwp_artifacts(*args.check_binaries)
        except (OSError, ValueError, subprocess.CalledProcessError) as err:
            sys.exit(str(err))
        return 0
    if not args.dwp_data or not args.loose_data:
        parser.error("dwp_data and loose_data are required unless --check-binaries is given")
    if Path(args.dwp_data).resolve() == Path(args.loose_data).resolve():
        parser.error("dwp_data and loose_data must be distinct recordings")
    try:
        if args.symfs:
            parse_symfs(args.symfs)
        styles = parse_styles_arg(args.styles)
    except ValueError as err:
        parser.error(str(err))
    seen_losses = set()
    ok = True
    cache_ctx = (
        contextlib.nullcontext(args.buildid_dir)
        if args.buildid_dir is not None
        else tempfile.TemporaryDirectory(prefix="dwp-buildid.")
    )
    try:
        with cache_ctx as buildid_dir:
            dwp_sampled, _ = perf_script(
                args.perf, args.dwp_data, keep_ip=True, symoff=True,
                symfs=args.symfs, buildid_dir=buildid_dir,
                seen_losses=seen_losses,
            )
            loose_sampled, _ = perf_script(
                args.perf, args.loose_data, keep_ip=True, symoff=True,
                symfs=args.symfs, buildid_dir=buildid_dir,
                seen_losses=seen_losses,
            )
            leaf = EXPECTED_DWP[0]
            dwp_dsos = {
                chain[0][1] for chain in dwp_sampled.values()
                if chain and leaf_symbol_and_offset(chain[0])[0] == leaf
            }
            loose_dsos = {
                chain[0][1] for chain in loose_sampled.values()
                if chain and leaf_symbol_and_offset(chain[0])[0] == leaf
            }
            if len(dwp_dsos) == 1 and len(loose_dsos) == 1:
                dwp_dso, loose_dso = next(iter(dwp_dsos)), next(iter(loose_dsos))
                dwp_bid = recorded_build_id(args.perf, args.dwp_data, dwp_dso)
                loose_bid = recorded_build_id(args.perf, args.loose_data, loose_dso)
                if dwp_bid == loose_bid:
                    raise ValueError(
                        f"expected distinct recorded build IDs for {dwp_dso} and {loose_dso}, both {dwp_bid}"
                    )
                if args.symfs:
                    symfs_dwp = resolve_symfs_path(args.symfs, dwp_dso)
                    symfs_loose = resolve_symfs_path(args.symfs, loose_dso)
                    verify_dwp_artifacts(
                        symfs_dwp, symfs_loose,
                        symfs=args.symfs, expected_ids=(dwp_bid, loose_bid),
                    )
                else:
                    dwp_exists = Path(dwp_dso).is_file()
                    loose_exists = Path(loose_dso).is_file()
                    if dwp_exists and loose_exists:
                        verify_dwp_artifacts(
                            Path(dwp_dso), Path(loose_dso),
                            expected_ids=(dwp_bid, loose_bid),
                        )
                    elif dwp_exists != loose_exists:
                        raise ValueError(f"expected both or neither recorded binaries on disk: {dwp_dso}, {loose_dso}")
                    else:
                        print(
                            f"dwp-mixed: recorded binaries not on disk ({dwp_dso}, {loose_dso}); "
                            "skipping offline .dwp/.dwo artifact verification",
                            file=sys.stderr,
                        )
            for a2l_style in styles:
                dwp_parsed = run_style(
                    args.perf, args.dwp_data, args.unwind_style, a2l_style,
                    symfs=args.symfs, buildid_dir=buildid_dir,
                    seen_losses=seen_losses,
                )
                loose_parsed = run_style(
                    args.perf, args.loose_data, args.unwind_style, a2l_style,
                    symfs=args.symfs, buildid_dir=buildid_dir,
                    seen_losses=seen_losses,
                )
                ok &= check_dwp_pair(a2l_style, loose_sampled, loose_parsed, dwp_sampled, dwp_parsed)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))
    if seen_losses:
        print("dwp-mixed: recording reported lost samples")
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
