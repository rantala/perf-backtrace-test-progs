#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Offline ELF and DWARF checks for mold-linked fixtures (`make check-mold`)."""

import argparse
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

from check_cases import check_uprobe_binary, eh_hdr_table, frame_tables, function_ranges, section_bytes

EXPECTED_V4_FRAMES = (
    ("compact_v4_inner", "inline_chain.h", 11, 11),
    ("compact_v4_outer", "unit_v4.c", 12, 12),
    ("compact_v4_caller", "unit_v4.c", 17, 17),
)
EXPECTED_MAIN_FRAMES = (
    ("compact_main_inner", "main.c", 36, 36),
    ("compact_main_outer", "main.c", 41, 41),
    ("main", "main.c", 73, 73),
)
EXPECTED_LEAF_FRAMES = (("compact_leaf", "main.c", 24, 32),)


def tool_env():
    return dict(os.environ, LC_ALL="C", DEBUGINFOD_URLS="")


def read_build_id(binary):
    out = subprocess.check_output(["readelf", "-n", str(binary)], env=tool_env(), text=True)
    match = re.search(r"Build ID: ([0-9a-f]+)", out)
    return match[1] if match else None


def parse_debuglink(raw):
    """Parse (filename, crc32) from .gnu_debuglink section bytes."""
    if len(raw) < 8:
        raise ValueError(f".gnu_debuglink too short ({len(raw)} bytes)")
    nul = raw.find(b"\x00")
    if nul <= 0 or nul >= len(raw) - 4:
        raise ValueError("malformed .gnu_debuglink filename")
    name = raw[:nul].decode("utf-8", errors="replace")
    crc = int.from_bytes(raw[-4:], "little")
    return name, crc


def parse_section_table(readelf_ws):
    """Return {name: (sh_type, size)} from `readelf -WS` output."""
    sections = {}
    for match in re.finditer(
        r"^\s*\[\s*\d+\]\s+(\S+)\s+(\S+)\s+[0-9a-fA-F]+\s+[0-9a-fA-F]+\s+([0-9a-fA-F]+)",
        readelf_ws,
        re.M,
    ):
        sections[match[1]] = (match[2], int(match[3], 16))
    return sections


def has_execute_only_load(readelf_wl):
    """Return True if any PT_LOAD segment has PF_X without PF_R."""
    for line in readelf_wl.splitlines():
        match = re.match(
            r"^\s*LOAD\s+0x[0-9a-fA-F]+\s+0x[0-9a-fA-F]+\s+0x[0-9a-fA-F]+\s+"
            r"0x[0-9a-fA-F]+\s+0x[0-9a-fA-F]+\s+([RWE ]+?)\s+0x[0-9a-fA-F]+\s*$",
            line,
        )
        if match and match[1].replace(" ", "") == "E":
            return True
    return False


def debug_info_summary(debug_info_text):
    """Return (versions, dead_names, live_names) from `readelf --debug-dump=info`."""
    versions = {int(v) for v in re.findall(r"^\s*Version:\s+(\d+)\s*$", debug_info_text, re.M)}
    dead = set(re.findall(r"\bcompact_dead_(?:v4|v5)_\d+\b", debug_info_text))
    live = {
        name
        for name in ("compact_v4_caller", "compact_leaf", "main")
        if re.search(rf"DW_AT_name\s*:.*\b{name}\b", debug_info_text)
    }
    return versions, dead, live


def has_advance_pc_from_zero(debug_line_text):
    """Return True if raw `readelf -wl` shows DW_LNS_advance_pc from PC 0."""
    for dist, target in re.findall(
        r"^\s*(?:\[0x[0-9a-fA-F]+\]\s+)?Advance PC by (\d+) to (0x[0-9a-fA-F]+)\s*$",
        debug_line_text,
        re.M,
    ):
        step = int(dist)
        if step > 0 and step == int(target, 16):
            return True
    return False


def find_call_unwind_pc(exe, sym_source, caller, callee):
    """Return return_addr - 1 for caller's direct call to callee."""
    ranges = function_ranges(sym_source)
    if caller not in ranges:
        raise ValueError(f"{sym_source}: missing symbol {caller}")
    lo, hi = ranges[caller]
    disasm = subprocess.check_output(
        ["objdump", "-d", f"--start-address={lo:#x}", f"--stop-address={hi:#x}", str(exe)],
        env=tool_env(), text=True,
    )
    match = re.search(
        rf"^\s*[0-9a-f]+:.*?\bcallq?\s+(?:0x)?[0-9a-f]+\s+<{re.escape(callee)}>\s*\n\s*([0-9a-f]+):",
        disasm,
        re.M,
    )
    if not match and callee in ranges:
        callee_va = ranges[callee][0]
        match = re.search(
            rf"^\s*[0-9a-f]+:.*?\bcallq?\s+(?:0x)?0*{callee_va:x}\b.*\n\s*([0-9a-f]+):",
            disasm,
            re.M,
        )
    if not match:
        raise ValueError(f"{exe}: could not find call from {caller} to {callee}")
    return int(match[1], 16) - 1


def _parse_symbolizer_block(exe, label, lines):
    if len(lines) < 2 or len(lines) % 2 != 0:
        raise ValueError(f"{exe} {label}: invalid symbolizer output {lines!r}")
    frames = []
    for i in range(0, len(lines), 2):
        func = lines[i]
        loc = lines[i + 1]
        if not func or func == "??":
            raise ValueError(f"{exe} {label}: unknown symbolized function {func!r}")
        match = re.match(r"^(.+?):(\d+)(?::\d+)?$", loc)
        if not match or match[1] == "??" or int(match[2]) <= 0:
            raise ValueError(f"{exe} {label}: unexpected symbolizer location {loc!r}")
        frames.append((func, f"{os.path.basename(match[1])}:{int(match[2])}"))
    return tuple(frames)


def symbolize_address(exe, addr):
    llvm_symbolizer = os.environ.get("LLVM_SYMBOLIZER", "llvm-symbolizer")
    out = subprocess.check_output(
        [llvm_symbolizer, "--no-debuginfod", "--inlines", "--functions=short", "-e", str(exe), f"{addr:#x}"],
        env=tool_env(), text=True,
    )
    lines = [line.strip() for line in out.splitlines() if line.strip()]
    return _parse_symbolizer_block(exe, f"{addr:#x}", lines)


def symbolize_function_lines(exe, sym_src, func_name):
    """Symbolize every instruction address in func_name using llvm-symbolizer."""
    ranges = function_ranges(sym_src)
    if func_name not in ranges:
        raise ValueError(f"{sym_src}: missing symbol {func_name}")
    lo, hi = ranges[func_name]
    disasm = subprocess.check_output(
        ["objdump", "-d", f"--start-address={lo:#x}", f"--stop-address={hi:#x}", str(exe)],
        env=tool_env(), text=True,
    )
    addrs = re.findall(r"^\s*([0-9a-f]+):\s+", disasm, re.M)
    if not addrs:
        raise ValueError(f"{exe}: no instructions found in {func_name}")
    llvm_symbolizer = os.environ.get("LLVM_SYMBOLIZER", "llvm-symbolizer")
    out = subprocess.check_output(
        [llvm_symbolizer, "--no-debuginfod", "--inlines", "--functions=short", "-e", str(exe), *(f"0x{a}" for a in addrs)],
        env=tool_env(), text=True,
    )
    blocks = []
    cur = []
    for raw in out.splitlines():
        line = raw.strip()
        if line:
            cur.append(line)
        elif cur:
            blocks.append(cur)
            cur = []
    if cur:
        blocks.append(cur)
    if len(blocks) != len(addrs):
        raise ValueError(
            f"{exe} {func_name}: expected {len(addrs)} symbolizer blocks, got {len(blocks)}"
        )
    return tuple(
        _parse_symbolizer_block(exe, f"0x{addr}", block)
        for addr, block in zip(addrs, blocks)
    )


def validate_symbolized_frames(frames, expected):
    """Return True if frames match expected (func, basename, min_line, max_line) specs."""
    if len(frames) != len(expected):
        return False
    for (func, loc), (want_func, want_file, min_line, max_line) in zip(frames, expected):
        if func != want_func:
            return False
        match = re.fullmatch(rf"{re.escape(want_file)}:([1-9]\d*)", loc)
        if not match or not min_line <= int(match[1]) <= max_line:
            return False
    return True


def check_compact_mold(bin_dir, check, errors):
    names = ("control", "compact", "split", "compact-split")
    exes = {n: bin_dir / f"compact-mold-{n}" for n in names}
    build_ids = set()
    sizes = {}
    symbolized = {}
    for name, exe in exes.items():
        check(exe.is_file(), f"{exe}: missing executable")
        bid = read_build_id(exe)
        check(bid is not None, f"{exe}: missing GNU build ID")
        build_ids.add(bid)
        dbg = Path(f"{exe}.dbg")
        is_split = name in ("split", "compact-split")
        check(dbg.is_file() == is_split, f"{dbg}: expected exists={is_split}")
        debug_src = dbg if is_split else exe
        if is_split and dbg.is_file():
            _, link_raw = section_bytes(exe, ".gnu_debuglink")
            try:
                link_name, link_crc = parse_debuglink(link_raw)
                actual_crc = zlib.crc32(dbg.read_bytes()) & 0xFFFFFFFF
                check(
                    link_name == dbg.name and link_crc == actual_crc,
                    f"{exe}: debuglink ({link_name!r}, {link_crc:#x}) != ({dbg.name!r}, {actual_crc:#x})",
                )
            except ValueError as err:
                errors.append(f"{exe}: {err}")
            dbg_secs = parse_section_table(subprocess.check_output(["readelf", "-WS", str(dbg)], env=tool_env(), text=True))
            check(
                dbg_secs.get(".text", ("", 0))[0] == "NOBITS",
                f"{dbg}: expected .text to be NOBITS, got {dbg_secs.get('.text')}",
            )
        secs = parse_section_table(subprocess.check_output(["readelf", "-WS", str(debug_src)], env=tool_env(), text=True))
        sizes[name] = secs.get(".debug_info", ("", 0))[1] + secs.get(".debug_line", ("", 0))[1]
        info_text = subprocess.check_output(["readelf", "--debug-dump=info", str(debug_src)], env=tool_env(), text=True)
        versions, dead, live = debug_info_summary(info_text)
        check(
            {4, 5}.issubset(versions),
            f"{debug_src}: expected DWARF versions 4 and 5, got {sorted(versions)}",
        )
        check(
            {"compact_v4_caller", "compact_leaf", "main"} == live,
            f"{debug_src}: missing live DIEs, got {sorted(live)}",
        )
        if name in ("compact", "compact-split"):
            check(not dead, f"{debug_src}: expected zero compact_dead_* DIEs, got {sorted(dead)}")
            raw_line = subprocess.check_output(["readelf", "-wl", str(debug_src)], env=tool_env(), text=True)
            check(
                has_advance_pc_from_zero(raw_line),
                f"{debug_src}: expected DW_LNS_advance_pc from 0 in raw .debug_line",
            )
        else:
            check(
                "compact_dead_v4_0" in dead and "compact_dead_v5_0" in dead,
                f"{debug_src}: expected dead DIEs before compaction, got {sorted(dead)}",
            )
        sym_src = debug_src if "compact_leaf" in function_ranges(debug_src) else exe
        try:
            pc_v4 = find_call_unwind_pc(exe, sym_src, "compact_v4_caller", "compact_leaf")
            pc_main = find_call_unwind_pc(exe, sym_src, "main", "compact_v4_caller")
            v4_frames = symbolize_address(exe, pc_v4)
            main_frames = symbolize_address(exe, pc_main)
            leaf_frames = symbolize_function_lines(exe, sym_src, "compact_leaf")
            check(
                validate_symbolized_frames(v4_frames, EXPECTED_V4_FRAMES),
                f"{exe}: unexpected v4 inline frames {v4_frames}",
            )
            check(
                validate_symbolized_frames(main_frames, EXPECTED_MAIN_FRAMES),
                f"{exe}: unexpected main inline frames {main_frames}",
            )
            check(
                bool(leaf_frames)
                and all(validate_symbolized_frames(frames, EXPECTED_LEAF_FRAMES) for frames in leaf_frames),
                f"{exe}: unexpected compact_leaf symbolization {leaf_frames}",
            )
            symbolized[name] = (v4_frames, main_frames, leaf_frames)
        except (ValueError, subprocess.CalledProcessError) as err:
            errors.append(f"{exe}: {err}")
        res = subprocess.run([exe, "1"], capture_output=True, text=True)
        check(res.returncode == 0, f"{exe}: smoke run failed: {res.stderr.strip()}")
    check(
        None not in build_ids and len(build_ids) == len(names),
        f"compact-mold-*: expected {len(names)} distinct build IDs, got {build_ids}",
    )
    check(
        sizes["compact"] < sizes["control"],
        f"compact-mold-compact debug size {sizes['compact']} not < control {sizes['control']}",
    )
    check(
        sizes["compact-split"] < sizes["split"],
        f"compact-mold-compact-split.dbg debug size {sizes['compact-split']} not < split {sizes['split']}",
    )
    if "control" in symbolized:
        want = symbolized["control"]
        for name in names[1:]:
            check(
                symbolized.get(name) == want,
                f"compact-mold-{name}: llvm-symbolizer {symbolized.get(name)} != control {want}",
            )


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("bin", type=Path, help="directory containing built fixtures")
    args = ap.parse_args(argv)
    errors = []

    def check(cond, msg):
        if not cond:
            errors.append(msg)

    check_compact_mold(args.bin, check, errors)

    check_uprobe_binary(args.bin / "uprobe-workload", lambda b: b == 0, check, errors)
    check_uprobe_binary(
        args.bin / "uprobe-workload-mold",
        lambda b: b >= 0x1000 and b % 0x1000 == 0,
        check,
        errors,
    )

    xonly = args.bin / "c-gcc-O2-xonly-mold"
    wl = subprocess.check_output(["readelf", "-Wl", str(xonly)], env=tool_env(), text=True)
    check(has_execute_only_load(wl), f"{xonly}: expected execute-only PT_LOAD (flags 'E')")
    xonly_bid = read_build_id(xonly)
    check(
        xonly_bid is not None and len(xonly_bid) == 64,
        f"{xonly}: expected 32-byte (64-hex) build ID, got {xonly_bid!r}",
    )
    plt_va, plt_bytes = section_bytes(xonly, ".plt")
    check(plt_va > 0 and len(plt_bytes) > 0, f"{xonly}: missing .plt section")
    plt_fdes = [
        (lo, hi)
        for lo, hi, _, _ in frame_tables(xonly)
        if lo < plt_va + len(plt_bytes) and hi > plt_va
    ]
    check(not plt_fdes, f"{xonly}: expected no FDE covering .plt, got {plt_fdes}")
    syms = subprocess.check_output(["readelf", "-Ws", str(xonly)], env=tool_env(), text=True)
    plt_syms = re.findall(r"\b0\s+FUNC\s+LOCAL\s+\S+\s+\d+\s+\S+\$plt\b", syms)
    check(bool(plt_syms), f"{xonly}: expected zero-sized local *$plt symbols")
    res = subprocess.run([xonly, "1"], capture_output=True, text=True)
    check(res.returncode == 0, f"{xonly}: smoke run failed: {res.stderr.strip()}")

    empty = args.bin / "eh-mold-empty-fde"
    empty_bid = read_build_id(empty)
    check(
        empty_bid is not None and len(empty_bid) == 64,
        f"{empty}: expected 32-byte (64-hex) build ID, got {empty_bid!r}",
    )
    hdr_va, _ = section_bytes(empty, ".eh_frame_hdr")
    count, entries, room = eh_hdr_table(empty)
    tombstone = (hdr_va + 0x7FFF_FFFF, hdr_va)
    check(
        count == room and len(entries) >= 8 and entries[-8:] == [tombstone] * 8,
        f"{empty}: expected 8 trailing tombstone entries {tombstone}, got {entries[-8:]}",
    )
    res = subprocess.run([empty, "1"], capture_output=True, text=True)
    check(res.returncode == 0, f"{empty}: smoke run failed: {res.stderr.strip()}")

    if errors:
        for err in errors:
            print(err, file=sys.stderr)
        return 1
    print(f"check-mold: OK ({args.bin})")
    return 0


if __name__ == "__main__":
    os.environ["LC_ALL"] = "C"
    os.environ["DEBUGINFOD_URLS"] = ""
    sys.exit(main())
