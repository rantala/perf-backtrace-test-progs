#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check PIE executable segment bias and perf probe file offsets for uprobes."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

NOP10 = bytes.fromhex("662e0f1f840000000000")
MIN_RO_FILESZ = 20480
LOAD_RE = re.compile(
    r"^\s*LOAD\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s+0x[0-9a-fA-F]+\s+"
    r"0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s+([RWE ]+?)\s+0x[0-9a-fA-F]+\s*$"
)
SYM_RE = re.compile(r"^([0-9a-fA-F]+) [tT] (\S+)$", re.M)
PROBE_DEF_RE = re.compile(r"^([pr]):\S+\s+(.+):0x([0-9a-fA-F]+)(?:\s|$)")


def tool_env():
    return dict(os.environ, LC_ALL="C", PERF_CONFIG=os.devnull, DEBUGINFOD_URLS="")


def parse_load_segments(readelf_out):
    """Return list of (offset, vaddr, filesz, memsz, flags) from readelf -h -Wl."""
    if not re.search(r"^\s*Type:\s+DYN\b", readelf_out, re.M):
        raise ValueError("expected ET_DYN (PIE) binary")
    segments = []
    for line in readelf_out.splitlines():
        match = LOAD_RE.match(line)
        if match:
            off, vaddr, filesz, memsz = (int(match[i], 16) for i in range(1, 5))
            flags = match[5].replace(" ", "")
            segments.append((off, vaddr, filesz, memsz, flags))
    if not segments:
        raise ValueError("no PT_LOAD segments found")
    return segments


def parse_symbols(nm_out):
    return {name: int(addr, 16) for addr, name in SYM_RE.findall(nm_out)}


def uprobe_pie_info(binary):
    """Inspect PIE segments, symbols, and NOP10 file offset for binary."""
    path = Path(binary)
    headers = subprocess.check_output(["readelf", "-h", "-Wl", str(path)], env=tool_env(), text=True)
    segments = parse_load_segments(headers)
    nm_out = subprocess.check_output(["nm", "--defined-only", str(path)], env=tool_env(), text=True)
    syms = parse_symbols(nm_out)
    for name in ("uprobe_target", "uprobe_mid"):
        if name not in syms:
            raise ValueError(f"{path}: missing symbol {name}")
    ro_filesz = max((filesz for _, _, filesz, _, flags in segments if "E" not in flags), default=0)
    if ro_filesz < MIN_RO_FILESZ:
        raise ValueError(
            f"{path}: expected non-executable PT_LOAD filesz >= {MIN_RO_FILESZ}, got {ro_filesz}"
        )
    target_va = syms["uprobe_target"]
    mid_va = syms["uprobe_mid"]
    exec_segs = [
        (off, vaddr, filesz, memsz)
        for off, vaddr, filesz, memsz, flags in segments
        if "E" in flags and vaddr <= target_va < vaddr + memsz and vaddr <= mid_va < vaddr + memsz
    ]
    if len(exec_segs) != 1:
        raise ValueError(f"{path}: expected one executable PT_LOAD covering target and mid, got {exec_segs}")
    exec_off, exec_vaddr, _exec_filesz, _exec_memsz = exec_segs[0]
    bias = exec_vaddr - exec_off
    if bias < 0:
        raise ValueError(f"{path}: negative executable segment bias {bias:#x}")
    target_off = target_va - bias
    mid_off = mid_va - bias
    data = path.read_bytes()
    if data[target_off : target_off + len(NOP10)] != NOP10:
        raise ValueError(f"{path}: missing 10-byte NOP at biased file offset {target_off:#x}")
    if bias > 0 and data[target_va : target_va + len(NOP10)] == NOP10:
        raise ValueError(f"{path}: unbiased st_value {target_va:#x} unexpectedly holds NOP10")
    return {
        "bias": bias,
        "ro_filesz": ro_filesz,
        "target_va": target_va,
        "target_off": target_off,
        "mid_va": mid_va,
        "mid_off": mid_off,
    }


def parse_probe_definition(output, expected_kind, expected_path, expected_off):
    matches = []
    for line in output.splitlines():
        match = PROBE_DEF_RE.match(line.strip())
        if match:
            matches.append((match[1], match[2], int(match[3], 16)))
    if len(matches) != 1:
        raise ValueError(f"expected one perf probe definition, got {matches!r} from {output!r}")
    kind, path, off = matches[0]
    if kind != expected_kind:
        raise ValueError(f"expected probe kind {expected_kind!r}, got {kind!r}")
    if path != expected_path:
        raise ValueError(f"expected probe path {expected_path!r}, got {path!r}")
    if off != expected_off:
        raise ValueError(f"expected file offset {expected_off:#x}, got {off:#x}")
    return off


def probe_definitions(perf, binary, info):
    resolved = str(Path(binary).resolve())
    checks = (
        ("uprobe_target", "p", info["target_off"]),
        ("uprobe_mid", "p", info["mid_off"]),
        ("uprobe_mid%return", "r", info["mid_off"]),
    )
    found = {}
    for spec, kind, want_off in checks:
        out = subprocess.check_output([perf, "probe", "-x", resolved, "-D", spec], env=tool_env(), text=True)
        found[spec] = parse_probe_definition(out, kind, resolved, want_off)
    return found


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--perf", default=os.getenv("PERF", "perf"))
    ap.add_argument("--offline", action="store_true", help="check ELF layout and NOP offsets without perf probe -D")
    ap.add_argument("control", help="GNU ld PIE control (bias == 0)")
    ap.add_argument("biased", nargs="+", help="mold/lld PIE binary (bias >= 0x1000, page-aligned)")
    args = ap.parse_args(argv)
    ok = True
    for role, path in [("control", args.control)] + [("biased", p) for p in args.biased]:
        info = uprobe_pie_info(path)
        bias = info["bias"]
        if role == "control" and bias != 0:
            print(f"{path}: expected bias 0x0 for control, got {bias:#x}")
            ok = False
            continue
        if role == "biased" and (bias < 0x1000 or bias % 0x1000 != 0):
            print(f"{path}: expected page-aligned bias >= 0x1000, got {bias:#x}")
            ok = False
            continue
        extra = ""
        if not args.offline:
            defs = probe_definitions(args.perf, path, info)
            extra = (
                f", probe target={defs['uprobe_target']:#x}"
                f" mid={defs['uprobe_mid']:#x}"
                f" mid%return={defs['uprobe_mid%return']:#x}"
            )
        print(
            f"{path}: bias={bias:#x} ro_filesz={info['ro_filesz']:#x} "
            f"target_va={info['target_va']:#x} target_off={info['target_off']:#x} "
            f"mid_off={info['mid_off']:#x}{extra}"
        )
    return 0 if ok else 1


if __name__ == "__main__":
    os.environ["LC_ALL"] = "C"
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))
