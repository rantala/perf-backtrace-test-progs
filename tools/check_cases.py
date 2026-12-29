# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check x86-64 workload properties without recording perf samples."""

import argparse
import os
import re
import signal
import subprocess
import sys
import tempfile
import zlib
from functools import cache
from pathlib import Path

from compare import ALIAS_SPIN
from check_uprobe_offset import uprobe_pie_info


def disassemble(binary, symbol):
    return subprocess.check_output(
        ["objdump", "-d", "--no-show-raw-insn", f"--disassemble={symbol}", binary],
        text=True,
    )


def row_rules(text):
    """Split a frames-interp row into rules, keeping "r3 (rbx)" as "r3"."""
    return re.sub(r"\b(r\d+) \([^)]*\)", r"\1", text).split()


def parse_frames(text):
    """Parse readelf --debug-dump=frames-interp output.

    Return (start, end, columns, rows) for each FDE, where columns are the
    names after LOC (CFA, ra, rbp, ...) and rows are (address, rules).
    """
    tables = []
    for block in text.split("\n\n"):
        fde = re.search(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", block)
        if fde:
            start, end = (int(value, 16) for value in fde.groups())
            header = re.search(r"^\s+LOC\s+(.+)$", block, re.M)
            # The FDE header also starts with a hex number, its section offset.
            body = block[header.end():] if header else ""
            rows = [
                (int(match[1], 16), row_rules(match[2]))
                for match in re.finditer(r"^([0-9a-f]+)\s+([^\n]+)$", body, re.M)
            ]
            tables.append((start, end, header[1].split() if header else [], rows))
    return tables


# x86-64 DWARF register numbers by readelf and llvm-dwarfdump name. APX
# %r16-%r31 are 130-145; readelf prints them as r130-r145.
READELF_X86_64 = {
    **{name: num for num, name in enumerate(("rax", "rdx", "rcx", "rbx", "rsi", "rdi", "rbp", "rsp"))},
    **{f"r{num}": num for num in range(8, 16)},
}
LLVM_X86_64 = {
    **{name.upper(): num for name, num in READELF_X86_64.items()},
    "RIP": 16,
    **{f"R{num}": 114 + num for num in range(16, 32)},
}


def readelf_rule(rule):
    """Normalize a readelf rule: u, s, c+N, v+N, exp, vexp, rN, or rN+M for a CFA."""
    m = re.fullmatch(r"([a-z]\w*)([+-]\d+)", rule)
    if m and m[1] not in ("c", "v"):
        reg = READELF_X86_64.get(m[1], int(m[1][1:]) if re.fullmatch(r"r\d+", m[1]) else None)
        return f"r{reg}{m[2]}" if reg is not None else rule
    return rule


def llvm_rule(rule, cfa=False):
    """Normalize an llvm-dwarfdump rule to the readelf_rule() vocabulary.

    llvm-dwarfdump leaves out zero offsets: RBP is rbp+0 as a CFA, [CFA]
    is c+0 and CFA is v+0.
    """
    if rule in ("undefined", "same"):
        return rule[0]
    if rule.startswith("[DW_OP") or rule.startswith("DW_OP"):
        return "exp" if rule[0] == "[" or cfa else "vexp"
    m = re.fullmatch(r"\[CFA([+-]\d+)?\]|CFA([+-]\d+)?|([A-Z]\w*)([+-]\d+)?", rule)
    if m and m[0].startswith("["):
        return f"c{m[1] or '+0'}"
    if m and m[0].startswith("CFA"):
        return f"v{m[2] or '+0'}"
    if m and m[3] in LLVM_X86_64:
        return f"r{LLVM_X86_64[m[3]]}{m[4] or ('+0' if cfa else '')}"
    return rule


def frame_sections(text, headers):
    """Split decoder output into {section: text} at the given header lines."""
    parts = re.split(rf"^({'|'.join(map(re.escape, headers))})$", text, flags=re.M)
    return {headers.index(parts[i]): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def readelf_frame_rows(text):
    """Return {(section, fde offset): {address: {regnum or "CFA": rule}}}.

    readelf prints no table for an FDE without instructions; its only row
    is then the CIE's initial row at the FDE's start.
    """
    sections = frame_sections(text, ("Contents of the .debug_frame section:", "Contents of the .eh_frame section:"))
    result = {}
    for section, body in sections.items():
        cies = {}
        for block in body.split("\n\n"):
            entry = re.search(r"^([0-9a-f]+) [0-9a-f]+ [0-9a-f]+ (?:CIE .* ra=(\d+)|FDE cie=([0-9a-f]+) "
                              r"pc=([0-9a-f]+)\.\.)", block, re.M)
            if not entry:
                continue
            header = re.search(r"^\s+LOC\s+(.+)\n((?:[0-9a-f]+ .*(?:\n|$))*)", block, re.M)
            ra = int(entry[2]) if entry[2] else cies.get(entry[3], (None, {}))[0]
            columns = []
            for name in header[1].split() if header else []:
                if name == "CFA":
                    columns.append("CFA")
                elif name == "ra":
                    columns.append(ra)
                else:
                    columns.append(READELF_X86_64.get(name, int(name[1:]) if re.fullmatch(r"r\d+", name) else None))
            rows = {}
            for m in re.finditer(r"^([0-9a-f]+)\s+(.+)$", header[2] if header else "", re.M):
                rows[int(m[1], 16)] = {
                    col: readelf_rule(rule) for col, rule in zip(columns, row_rules(m[2]))
                    if col is not None and rule != "u"
                }
            if entry[2]:
                cies[entry[1]] = (ra, rows.get(0, {}))
            else:
                result[(section, int(entry[1], 16))] = rows or {int(entry[4], 16): cies.get(entry[3], (None, {}))[1]}
    return result


def llvm_frame_rows(text):
    """Return llvm-dwarfdump --eh-frame rows in the readelf_frame_rows() form.

    Only .eh_frame is decoded: llvm-dwarfdump ignores the augmentation
    data of .debug_frame CIEs, which the GNU tools and both unwinders read.
    """
    sections = frame_sections(text, (".debug_frame contents:", ".eh_frame contents:"))
    result = {}
    for section, body in sections.items():
        if section != 1:
            continue
        for block in re.split(r"\n(?=[0-9a-f]{8} )", body):
            fde = re.match(r"([0-9a-f]{8}) [0-9a-f]+ [0-9a-f]+ FDE ", block)
            if not fde:
                continue
            rows = {}
            for m in re.finditer(r"^\s+0x([0-9a-f]+): CFA=(.*?): (.*)$|^\s+0x([0-9a-f]+): CFA=(.*)$", block, re.M):
                addr, cfa, rules = (m[1], m[2], m[3]) if m[1] else (m[4], m[5], "")
                row = {"CFA": llvm_rule(cfa, cfa=True)}
                for rule in re.split(r", (?=[A-Z][A-Z0-9]*=)", rules) if rules else []:
                    name, _, value = rule.partition("=")
                    if name in LLVM_X86_64 and value != "undefined":
                        row[LLVM_X86_64[name]] = llvm_rule(value)
                rows[int(addr, 16)] = row
            result[(section, int(fde[1], 16))] = rows
    return result


def compare_frame_rows(readelf_rows, llvm_rows):
    """Return (rows compared, mismatches) between the .eh_frame FDEs of both.

    Every FDE and every row must be in both. Expressions compare only as
    exp or vexp, since the two tools print their operands differently.
    """
    compared, mismatches = 0, []
    mine = {key: rows for key, rows in readelf_rows.items() if key[0] == 1}
    for key in sorted(mine.keys() | llvm_rows.keys()):
        if key not in mine or key not in llvm_rows:
            mismatches.append(f"FDE {key[1]:#x} only in {'llvm-dwarfdump' if key in llvm_rows else 'readelf'}")
            continue
        for addr in sorted(mine[key].keys() | llvm_rows[key].keys()):
            # A row without any rule (a CIE without instructions) is the
            # same as no row: llvm-dwarfdump prints none.
            ours, theirs = mine[key].get(addr) or None, llvm_rows[key].get(addr) or None
            if ours != theirs:
                mismatches.append(f"FDE {key[1]:#x} at {addr:#x}: readelf {ours}, llvm-dwarfdump {theirs}")
            compared += 1
    return compared, mismatches


@cache
def frame_tables(binary):
    frames = subprocess.check_output(
        ["readelf", "--debug-dump=frames-interp", binary],
        text=True,
    )
    return parse_frames(frames)


def frame_entries(binary):
    return [(start, end, rows) for start, end, _, rows in frame_tables(binary)]


def row_at(rows, pc):
    return next((rules for addr, rules in reversed(rows) if addr <= pc), [])


def frame_row(binary, pc):
    for start, end, rows in frame_entries(binary):
        if start <= pc < end:
            return row_at(rows, pc)
    return []


def columns_at(tables, pc):
    """Return the rule row at pc keyed by column name (CFA, ra, rbp)."""
    for start, end, columns, rows in tables:
        if start <= pc < end:
            return dict(zip(columns, row_at(rows, pc)))
    return {}


def frame_columns(binary, pc):
    return columns_at(frame_tables(binary), pc)


def unwind_pc(binary, symbol, callee="spin"):
    """Return the PC an unwinder looks up for symbol's frame while callee runs.

    That is the return address of the call minus one, which lies inside the
    call instruction. None if symbol has no direct call to callee.
    """
    match = re.search(
        rf"^\s*[0-9a-f]+:\s+callq?\s+[0-9a-f]+ <{callee}>\n\s*([0-9a-f]+):",
        disassemble(binary, symbol),
        re.M,
    )
    return int(match[1], 16) - 1 if match else None


def function_ranges(binary):
    symbols = subprocess.check_output(["nm", "-S", "--defined-only", binary], text=True)
    return {
        name: (int(start, 16), int(start, 16) + int(size, 16))
        for start, size, name in re.findall(r"^(\w+) (\w+) [tT] (\S+)$", symbols, re.M)
    }


@cache
def spin_fp_ranges(binary):
    """Return spin's size and symbol-relative ranges with a live frame pointer."""
    bounds = function_ranges(binary).get("spin")
    for start, end, columns, rows in frame_tables(binary):
        if (start, end) != bounds:
            continue
        live = []
        for i, (pc, rules) in enumerate(rows):
            cols = dict(zip(columns, rules))
            if cols.get("CFA") in ("rsp+8", "rsp+16", "esp+4", "esp+8"):
                continue
            if not ((cols.get("CFA") == "rbp+16" and cols.get("rbp") == "c-16")
                    or (cols.get("CFA") == "ebp+8" and cols.get("ebp") == "c-8")):
                raise ValueError(f"{binary}: unexpected spin frame at {pc:#x}: {cols}")
            stop = rows[i + 1][0] if i + 1 < len(rows) else end
            live.append(range(pc - start, stop - start))
        if live:
            return end - start, live
    raise ValueError(f"{binary}: spin has no frame-pointer range, rebuild the -fp workload")


def eh_hdr_table(binary):
    """Return (fde_count, entries, room) of a version 1 .eh_frame_hdr.

    The table may be datarel or pcrel sdata4. entries holds the decoded
    (initial_location, FDE address) pairs that fit in the section, and room
    is how many pairs fit.
    """
    info = eh_hdr_info(binary)
    return (info["count"], info["entries"], info["room"]) if info else (0, [], 0)


def eh_hdr_info(binary):
    """Decode an .eh_frame_hdr with sdata4/sdata8 pointers and a udata4 count.

    Return a dict with version, ptr_enc, table_enc, eh_frame (the decoded
    eh_frame_ptr), count, entries and room, or None for other layouts.
    """
    va, data = section_bytes(binary, ".eh_frame_hdr")
    if len(data) < 4 or data[1] not in (0x1B, 0x1C, 0x3B, 0x3C) or data[2] != 0x03 or data[3] not in (0x1B, 0x1C, 0x3B, 0x3C):
        return None
    ptr_size = 8 if (data[1] & 0x0F) == 0x0C else 4
    count_off = 4 + ptr_size
    table_off = count_off + 4
    if len(data) < table_off:
        return None
    elem_size = 8 if (data[3] & 0x0F) == 0x0C else 4
    stride = 2 * elem_size

    def value(pos, enc, width):
        base = va + pos if (enc & 0x70) == 0x10 else va
        return base + int.from_bytes(data[pos : pos + width], "little", signed=True)

    count = int.from_bytes(data[count_off:table_off], "little")
    room = (len(data) - table_off) // stride
    return {
        "version": data[0],
        "ptr_enc": data[1],
        "table_enc": data[3],
        "eh_frame": value(4, data[1], ptr_size),
        "count": count,
        "entries": [
            (value(pos, data[3], elem_size), value(pos + elem_size, data[3], elem_size))
            for pos in range(table_off, table_off + stride * min(count, room), stride)
        ],
        "room": room,
    }


def section_bytes(binary, name):
    """Return (address, contents) of section name, or (0, b"") if absent."""
    secs = subprocess.check_output(["readelf", "-WS", binary], text=True)
    m = re.search(
        rf"^\s*\[\s*\d+\]\s+{re.escape(name)}\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)", secs, re.M
    )
    if not m:
        return 0, b""
    va, off, size = (int(v, 16) for v in m.groups())
    return va, Path(binary).read_bytes()[off : off + size]


def cie_block(raw_frames, lo, hi):
    """Return the `readelf -wfN` text of the CIE used by the FDE covering [lo, hi)."""
    for cie, start, end in re.findall(r" FDE cie=([0-9a-f]+) pc=([0-9a-f]+)\.\.([0-9a-f]+)", raw_frames):
        if (int(start, 16), int(end, 16)) == (lo, hi):
            m = re.search(rf"^{cie} [0-9a-f]+ [0-9a-f]+ CIE\n(.*?)(?:\n\n|\Z)", raw_frames, re.M | re.S)
            return m[1] if m else ""
    return ""


def check_uprobe_binary(up, want_bias, check, errors):
    """Verify uprobe_target's nop10, entry CFI, .eh_frame_hdr, calls, PIE bias, and smoke runs."""
    up = Path(up)
    up_syms = function_ranges(up)
    up_raw = subprocess.check_output(["objdump", "-d", "--disassemble=uprobe_target", up], text=True)
    check(
        re.search(r"<uprobe_target>:\n\s*[0-9a-f]+:\s+66 2e 0f 1f 84 00 00\s+cs nopw 0x0\(%rax,%rax,1\)\n"
                  r"\s*[0-9a-f]+:\s+00 00 00\s*\n", up_raw),
        f"{up}: uprobe_target must start with the 10-byte NOP 66 2e 0f 1f 84 00 00 00 00 00",
    )
    up_start = up_syms.get("uprobe_target", (0, 0))[0]
    check(bool(up_start), f"{up}: missing uprobe_target symbol")
    check(frame_columns(up, up_start) == {"CFA": "rsp+8", "ra": "c-8"},
          f"{up}: uprobe_target entry row {frame_columns(up, up_start)}")
    check(bool(section_bytes(up, ".eh_frame_hdr")[1]),
          f"{up}: missing .eh_frame_hdr section")
    for caller, callee in (("uprobe_mid", "spin"), ("uprobe_outer", "uprobe_mid"),
                           ("uprobe_loop", "uprobe_target"), ("main", "uprobe_outer"), ("main", "uprobe_loop")):
        check(re.search(rf"\bcallq?\s+[0-9a-f]+ <{callee}>", disassemble(up, caller)),
              f"{up}: {caller} must call {callee}")
    try:
        up_info = uprobe_pie_info(up)
        check(want_bias(up_info["bias"]), f"{up}: unexpected executable segment bias {up_info['bias']:#x}")
    except (OSError, ValueError, subprocess.CalledProcessError) as err:
        errors.append(str(err))
    for sc in ("uretprobe", "uprobe_entry"):
        res = subprocess.run([up, "1", sc], capture_output=True, text=True)
        check(res.returncode == 0, f"{up} {sc}: {res.stderr.strip()}")


def check_overlap(binary, check):
    symbols = function_ranges(binary)
    start, _ = symbols["bridge"]
    prefix, prefix_end = symbols["fde_prefix"]
    tail, tail_end = symbols["fde_tail"]
    # Join the index entry to the actual FDE address, since the two records
    # have identical initial PCs. Only the shorter record should be indexed.
    unwind = subprocess.check_output(["llvm-readelf", "--unwind", binary], text=True)
    indexed = re.findall(rf"initial_location: {start:#x}\s+address: (0x\w+)", unwind)
    records = re.findall(
        rf"\[(0x\w+)\] FDE [^\n]*\n\s*initial_location: {start:#x}\s+address_range: (0x\w+)",
        unwind,
    )
    ranges = sorted((start + int(length, 16), address) for address, length in records)
    check(
        len(ranges) == 2 and indexed == [ranges[0][1]]
        and start <= prefix < prefix_end == ranges[0][0] == tail < tail_end <= ranges[1][0],
        f"{binary}: expected both FDEs at the prefix and only the unindexed FDE at the tail",
    )


def check_nested(binary, check, *, control, nohdr=False, outer_first=False):
    symbols = function_ranges(binary)
    start, _ = symbols["bridge"]
    prefix, prefix_end = symbols["fde_prefix"]
    inner, inner_end = symbols["fde_inner"]
    tail, tail_end = symbols["fde_tail"]
    raw_entries = []
    for lo, hi, rows in frame_entries(binary):
        if lo >= tail_end or hi <= start:
            continue
        raw_entries.append((lo, hi))
        # Check each covering FDE independently where their ranges overlap.
        for pc in (prefix, inner, tail):
            if lo <= pc < hi:
                row = row_at(rows, pc)
                check(row == ["rsp+48", "c-8"],
                      f"{binary}: unexpected rules at {pc:#x} in FDE starting at {lo:#x}: {row}")
    entries = sorted(raw_entries)
    unwind = subprocess.check_output(["llvm-readelf", "--unwind", binary], text=True)
    locations = re.findall(r"initial_location: (0x\w+)\s+address:", unwind)
    indexed = [int(pc, 16) for pc in locations if start <= int(pc, 16) < tail_end]
    expected_indexed = [] if nohdr else ([start] if control else [start, inner])
    check(
        start < prefix < prefix_end == inner < inner_end == tail < tail_end
        and entries and entries[0][0] == start and entries[0][1] >= tail_end
        and entries[1:] == ([] if control else [(inner, tail)])
        and indexed == expected_indexed,
        f"{binary}: unexpected FDE ranges {entries} or index {indexed}",
    )
    if nohdr:
        secs = subprocess.check_output(["readelf", "-WS", binary], text=True)
        check(".eh_frame_hdr" not in secs, f"{binary}: unexpected .eh_frame_hdr")
        expected_order = (
            [entries[0], (inner, tail)] if outer_first else [(inner, tail), entries[0]]
        )
        check(
            raw_entries == expected_order,
            f"{binary}: expected raw FDE order {expected_order}, got {raw_entries}",
        )


def fde_block(raw_frames, lo, hi):
    m = re.search(rf"FDE .* pc=0*{lo:x}\.\.0*{hi:x}\n(.*?)(?:\n\n|\Z)", raw_frames, re.S)
    return m[1] if m else ""


def check_realign(binary, check, control):
    symbols = function_ranges(binary)
    raw = subprocess.check_output(["readelf", "-wfN", binary], text=True)
    for width, base in ((32, "rbx"), (64, "r14")):
        caller, wrapper = f"caller_{width}", f"wrapper_{width}"
        code = disassemble(binary, caller)
        sites = re.findall(rf"callq?\s+[0-9a-f]+ <{wrapper}>\n\s*([0-9a-f]+):", code)
        insns = [
            " ".join(m[1].split())
            for m in re.finditer(r"^\s*[0-9a-f]+:\s+(.+?)\s*$", code, re.M)
        ]
        call_idxs = [
            i for i, insn in enumerate(insns)
            if re.fullmatch(rf"callq?\s+[0-9a-f]+ <{wrapper}>", insn)
        ]
        mask_idx = next(
            (i for i, insn in enumerate(insns) if insn == "and $0xffffffffffffffc0,%rsp"),
            None,
        )

        def rsp_mods(seq):
            return [
                insn for insn in seq
                if re.match(r"^(?:push|pop|leave)\b", insn) or re.search(r",%rsp$", insn)
            ]

        check(
            len(sites) == 2
            and len(call_idxs) == 2
            and mask_idx is not None
            and mask_idx < call_idxs[0]
            and rsp_mods(insns[mask_idx : call_idxs[0]]) == ["and $0xffffffffffffffc0,%rsp", "sub $0x10,%rsp"]
            and rsp_mods(insns[call_idxs[0] + 1 : call_idxs[1]]) == ["sub $0x10,%rsp"],
            f"{binary}: unexpected alignment sequence in {caller}: {insns}",
        )
        for site in sites:
            cols = frame_columns(binary, int(site, 16) - 1)
            check(cols.get("CFA") == base + "+16" and cols.get("ra") == "c-8",
                  f"{binary}: {caller} must depend on restored {base}, got {cols}")

        code = disassemble(binary, wrapper)
        pc = unwind_pc(binary, wrapper, f"spin_{width}")
        cols = frame_columns(binary, pc) if pc else {}
        mask = rf"and\s+[$]{(1 << 64) - width:#x},%rsp"
        saves = r"push\s+%rbx.*?push\s+%r14"
        order = saves + ".*?" + mask if control else mask + ".*?" + saves
        check(re.search(order + r".*?xor\s+%ebx,%ebx.*?xor\s+%r14d,%r14d.*?call", code, re.S),
              f"{binary}: unexpected mask, saves or clobbers in {wrapper}")
        block = fde_block(raw, *symbols[wrapper])
        for number, reg, offset in ((3, "rbx", 8), (14, "r14", 16)):
            rule = f"c-{16 + offset}" if control else "exp"
            check(cols.get("CFA") == "rbp+16" and cols.get(reg) == rule,
                  f"{binary}: unexpected {wrapper} rules {cols}")
            if not control:
                expr = (f"DW_CFA_expression: r{number} ({reg}) (DW_OP_breg6 (rbp): 0; "
                        f"DW_OP_const1s: -{width}; DW_OP_and; DW_OP_const1u: {width + offset}; DW_OP_minus)")
                check(expr in block, f"{binary}: {wrapper} missing {expr}")
    subprocess.run([binary, "1"], check=True)


def check_fp_chain(binary, check, control):
    symbols = function_ranges(binary)
    entries = frame_entries(binary)
    for symbol in ("main", "outer", "bridge", "leaf"):
        start, end = symbols[symbol]
        check(any(lo <= start and end <= hi for lo, hi, _ in entries),
              f"{binary}: missing FDE for {symbol}")
    pc = unwind_pc(binary, "bridge", "fp_first")
    check(pc and frame_row(binary, pc) == ["rsp+32", "c-8"]
          and re.search(r"movq?\s+\$0x0,\(%rsp\)", disassemble(binary, "bridge")),
          f"{binary}: bridge must use rsp+32 with a zero word at rsp")
    for caller, callee in (("fp_first", "fp_second"), ("fp_second", "fp_third"), ("fp_third", "leaf")):
        pc = unwind_pc(binary, caller, callee)
        code = disassemble(binary, caller)
        check(pc and re.search(r"push\s+%rbp.*?mov\s+%rsp,%rbp", code, re.S),
              f"{binary}: expected frame-pointer call from {caller} to {callee}")
        if control:
            check(pc and frame_columns(binary, pc) == {"CFA": "rbp+16", "rbp": "c-16", "ra": "c-8"},
                  f"{binary}: missing frame-pointer rules in {caller}")
        else:
            start, end = symbols[caller]
            check(all(hi <= start or end <= lo for lo, hi, _ in entries),
                  f"{binary}: unexpected FDE in {caller}")
    subprocess.run([binary, "1"], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bin", type=Path)
    args = parser.parse_args()
    errors = []

    def check(condition, message):
        if not condition:
            errors.append(message)

    # The leaf also needs a frame pointer so the kernel walk sees shlib_cb.
    for compiler in ("gcc", "clang"):
        fp = args.bin / f"c-{compiler}-O2-fp"
        lib = args.bin / f"libwork-{compiler}-O2-fp.so"
        for binary, functions in ((fp, ("spin", "shlib_cb", "scenario_shlib", "main")),
                                  (lib, ("lib_inner", "lib_outer"))):
            for func in functions:
                code = disassemble(binary, func)
                check(re.search(r"pushq?\s+%rbp.*?movq?\s+%rsp,%rbp", code, re.S),
                      f"{binary}: {func} is missing its frame pointer")
        try:
            spin_fp_ranges(fp)
        except ValueError as err:
            errors.append(str(err))
        check(subprocess.run([fp, "1", "c_shlib"]).returncode == 0, f"{fp}: c_shlib failed")

        workload = args.bin / f"c-{compiler}-O2"
        corner = args.bin / f"corner-{compiler}-O2"
        workload_info = subprocess.check_output(["readelf", "--debug-dump=info", workload], text=True)
        check("store_sink" not in workload_info, f"{workload}: unexpected store_sink inline helper in DWARF info")
        for binary, symbol in (
            (workload, "recurse"),
            (corner, "recurse"),
            (corner, "deep"),
        ):
            code = disassemble(binary, symbol)
            check(
                re.search(rf"\bcallq?\s+[0-9a-f]+ <{symbol}>", code),
                f"{binary}: {symbol} has no recursive call",
            )

        cpp = args.bin / f"cpp-{compiler}-O2"
        check(
            re.search(r"\bcallq?\s+\*", disassemble(cpp, "_Z16scenario_virtuali")),
            f"{cpp}: scenario_virtual must call work indirectly",
        )
        check(
            re.search(r"\bcallq?\s+[0-9a-f]+ <spin>", disassemble(workload, "shlib_cb")),
            f"{workload}: shlib_cb must retain its frame while calling spin",
        )

        # The call PC selects the same CFI row as the saved return PC minus one.
        for symbol, low, high in (
            ("bigframe", 96 * 1024, 97 * 1024),
            ("boundary_frame", 65000, 65528),
        ):
            code = disassemble(corner, symbol)
            call = re.search(
                r"^\s*([0-9a-f]+):\s+callq?\s+[0-9a-f]+ <spin>$", code, re.M
            )
            row = frame_row(corner, int(call[1], 16)) if call else []
            cfa = re.fullmatch(r"rsp\+(\d+)", row[0]) if row else None
            check(
                cfa and low <= int(cfa[1]) < high,
                f"{corner}: {symbol} needs an rsp-based CFA in [{low}, {high}) at spin, got {row}",
            )

    for name in ("cfi-bridge-control", "cfi-bridge-fp", "cfi-bridge-frameless",
                 "fp-stride-limit", "fp-stride-over", "fp-stride-control"):
        binary = args.bin / name
        symbols = function_ranges(binary)
        entries = frame_entries(binary)
        for symbol in ("main", "outer", "leaf", "bridge"):
            start, end = symbols[symbol]
            if symbol == "bridge" and not name.endswith("-control"):
                check(
                    all(hi <= start or end <= lo for lo, hi, _ in entries),
                    f"{binary}: unexpected FDE in bridge",
                )
            else:
                check(
                    any(lo <= start and end <= hi for lo, hi, _ in entries),
                    f"{binary}: missing FDE for {symbol}",
                )
        code = disassemble(binary, "bridge")
        has_fp = re.search(r"\bmovq?\s+%rsp,%rbp", code)
        check(bool(has_fp) == (name != "cfi-bridge-frameless"), f"{binary}: unexpected bridge prologue")
        if name.startswith("fp-stride-"):
            stride = 16384 if name == "fp-stride-limit" else 16400
            check(re.search(rf"\bsubq?\s+\${stride - 16:#x},%rsp", code),
                  f"{binary}: unexpected stack allocation for {stride}-byte stride")
            # The bridge checks the distance to the live caller's frame pointer.
            subprocess.run([binary, "1"], check=True)

    check_realign(args.bin / "cfi-realign", check, control=False)
    check_realign(args.bin / "cfi-realign-control", check, control=True)
    check_fp_chain(args.bin / "fp-chain", check, control=False)
    check_fp_chain(args.bin / "fp-chain-control", check, control=True)
    check(section_bytes(args.bin / "fp-chain", ".text") == section_bytes(args.bin / "fp-chain-control", ".text"),
          "fp-chain variants differ in .text")

    check_overlap(args.bin / "fde-overlap", check)
    check_nested(args.bin / "fde-nested", check, control=False)
    check_nested(args.bin / "fde-nested-control", check, control=True)
    check_nested(args.bin / "fde-nested-nohdr-inner", check, control=False, nohdr=True, outer_first=False)
    check_nested(args.bin / "fde-nested-nohdr-outer", check, control=False, nohdr=True, outer_first=True)
    for name in ("fde-nested", "fde-nested-nohdr-inner", "fde-nested-nohdr-outer"):
        res = subprocess.run([args.bin / name, "1", "fde_nested_tail"], capture_output=True, text=True)
        check(res.returncode == 0, f"{name} fde_nested_tail: {res.stderr.strip()}")

    # Verify zero-range FDE before live FDE, split PT_LOAD .eh_frame, omitted search table, and DWARF-64 .debug_frame.
    zr = args.bin / "fde-zero-range"
    zr_syms = function_ranges(zr)
    zr_bridge = zr_syms["bridge"]
    zr_raw = subprocess.check_output(["readelf", "-wfN", zr], text=True)
    zr_fdes = [(int(lo, 16), int(hi, 16)) for lo, hi in re.findall(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", zr_raw)]
    check(
        ".eh_frame_hdr" not in subprocess.check_output(["readelf", "-WS", zr], text=True)
        and (zr_bridge[0], zr_bridge[0]) in zr_fdes
        and any(lo == zr_bridge[0] and hi >= zr_bridge[1] for lo, hi in zr_fdes)
        and zr_fdes.index((zr_bridge[0], zr_bridge[0])) < next(
            i for i, (lo, hi) in enumerate(zr_fdes) if lo == zr_bridge[0] and hi >= zr_bridge[1]
        ),
        f"{zr}: expected zero-range FDE before live FDE covering bridge",
    )
    check(subprocess.run([zr, "1"], capture_output=True).returncode == 0, f"{zr}: smoke run failed")

    split_ctrl = args.bin / "eh-split-phdr-control"
    split_secs = subprocess.check_output(["readelf", "-WS", split_ctrl], text=True)
    m_eh = re.search(r"\.eh_frame\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)", split_secs)
    m_hdr = re.search(r"\.eh_frame_hdr\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)", split_secs)
    check(
        m_eh is not None and m_hdr is not None
        and (int(m_eh[1], 16) - int(m_eh[2], 16)) != (int(m_hdr[1], 16) - int(m_hdr[2], 16)),
        f"{split_ctrl}: expected distinct vaddr-offset deltas for .eh_frame and .eh_frame_hdr",
    )
    split_sstrip = args.bin / "eh-split-phdr-sstrip"
    check(
        "Number of section headers:         0"
        in subprocess.check_output(["readelf", "-h", split_sstrip], text=True),
        f"{split_sstrip}: expected stripped section headers",
    )
    split_ids = {}
    for b in (split_ctrl, split_sstrip):
        notes = subprocess.run(["readelf", "-n", b], capture_output=True, text=True, check=True).stdout
        bid = re.search(r"Build ID: ([0-9a-f]+)", notes)
        split_ids[b.name] = bid[1] if bid else None
        check(subprocess.run([b, "1"], capture_output=True).returncode == 0, f"{b}: smoke run failed")
    ctrl_bid = split_ids.get("eh-split-phdr-control")
    sstrip_bid = split_ids.get("eh-split-phdr-sstrip")
    check(
        ctrl_bid is not None and sstrip_bid is not None
        and sstrip_bid == ctrl_bid[:-2] + f"{int(ctrl_bid[-2:], 16) ^ 0x53:02x}",
        f"eh-split-phdr-*: expected sstrip build ID = control ^ 0x53, got {split_ids}",
    )

    def exec_load_bytes(path):
        wl = subprocess.check_output(["readelf", "-Wl", path], text=True)
        segs = re.findall(
            r"^\s*LOAD\s+0x([0-9a-fA-F]+)\s+0x([0-9a-fA-F]+)\s+0x[0-9a-fA-F]+\s+"
            r"0x([0-9a-fA-F]+)\s+0x[0-9a-fA-F]+\s+R E\s+",
            wl,
            re.M,
        )
        raw = Path(path).read_bytes()
        return [(int(va, 16), raw[int(off, 16) : int(off, 16) + int(fsz, 16)]) for off, va, fsz in segs]

    check(
        bool(exec_load_bytes(split_ctrl)) and exec_load_bytes(split_sstrip) == exec_load_bytes(split_ctrl),
        f"{split_sstrip}: executable PT_LOAD segment differs from {split_ctrl}",
    )
    symmap_path = args.bin.resolve().parent / "build" / "frame" / "eh-split-phdr-sstrip.syms.json"
    if not symmap_path.is_file():
        symmap_path = Path(__file__).resolve().parent.parent / "build" / "frame" / "eh-split-phdr-sstrip.syms.json"
    check(symmap_path.is_file(), f"missing {symmap_path}")
    if symmap_path.is_file():
        import json
        symmap = json.loads(symmap_path.read_text(encoding="utf-8"))
        ctrl_ranges = function_ranges(split_ctrl)
        want_syms = {s: list(ctrl_ranges[s]) for s in ("leaf", "bridge", "outer", "main", "_start")}
        check(
            symmap.get("dso") == "eh-split-phdr-sstrip"
            and symmap.get("build_id") == sstrip_bid
            and symmap.get("symbols") == want_syms,
            f"{symmap_path}: unexpected symbol map {symmap!r} (expected bid={sstrip_bid}, syms={want_syms})",
        )

    omit = args.bin / "eh-omit-table"
    omit_secs = subprocess.check_output(["readelf", "-WS", omit], text=True)
    m_ohdr = re.search(
        r"^\s*\[\s*\d+\]\s+\.eh_frame_hdr\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)",
        omit_secs,
        re.M,
    )
    m_oeh = re.search(
        r"^\s*\[\s*\d+\]\s+\.eh_frame\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)",
        omit_secs,
        re.M,
    )
    if m_ohdr and m_oeh:
        hdr_va, hdr_off, hdr_sz = (int(v, 16) for v in m_ohdr.groups())
        eh_va = int(m_oeh[1], 16)
        hdr_bytes = omit.read_bytes()[hdr_off : hdr_off + hdr_sz]
        ptr_ok = (
            hdr_sz >= 8
            and hdr_bytes[1] == 0x1B
            and hdr_va + 4 + int.from_bytes(hdr_bytes[4:8], "little", signed=True) == eh_va
        )
        check(
            hdr_sz >= 8 and hdr_bytes[0] == 1 and hdr_bytes[2] == 0xFF and hdr_bytes[3] == 0xFF and ptr_ok,
            f"{omit}: expected v1 .eh_frame_hdr with DW_EH_PE_omit count/table and valid eh_frame_ptr",
        )
    else:
        errors.append(f"{omit}: missing .eh_frame_hdr or .eh_frame section")
    check(subprocess.run([omit, "1"], capture_output=True).returncode == 0, f"{omit}: smoke run failed")

    # The patched search tables differ from the control only in the entries
    # for leaf and bridge (the last two FDEs) or in fde_count.
    hdr_names = ("control", "unsorted", "short", "long", "version", "pcrel", "datarel", "tombstone")
    hdr_info = {name: eh_hdr_info(args.bin / f"eh-hdr-{name}") for name in hdr_names}
    hdr_tables = {name: eh_hdr_table(args.bin / f"eh-hdr-{name}") for name in hdr_names}
    hdr_syms = function_ranges(args.bin / "eh-hdr-control")
    ctrl_count, ctrl_entries, ctrl_room = hdr_tables["control"]
    check(
        ctrl_count == ctrl_room
        and ctrl_entries == sorted(ctrl_entries)
        and [loc for loc, _ in ctrl_entries[-2:]] == [hdr_syms["leaf"][0], hdr_syms["bridge"][0]],
        f"eh-hdr-control: expected a full sorted table ending with leaf and bridge, got {ctrl_entries}",
    )
    swapped = ctrl_entries[:-2] + ctrl_entries[-1:] + ctrl_entries[-2:-1]
    ctrl_hdr_va, _ = section_bytes(args.bin / "eh-hdr-control", ".eh_frame_hdr")
    for name, (count, entries, room), ok in (
        ("unsorted", hdr_tables["unsorted"], lambda c, e: c == ctrl_count and e == swapped),
        ("short", hdr_tables["short"], lambda c, e: c == ctrl_count - 1 and e == ctrl_entries[:-1]),
        ("long", hdr_tables["long"], lambda c, e: c == ctrl_count + 4 and c > ctrl_room and e == ctrl_entries),
        (
            "tombstone",
            hdr_tables["tombstone"],
            lambda c, e: c == ctrl_count and e == ctrl_entries[:-1] + [(ctrl_hdr_va + 0x7FFF_FFFF, ctrl_hdr_va)],
        ),
    ):
        check(ok(count, entries), f"eh-hdr-{name}: unexpected fde_count {count} or table {entries}")
    # The other copies decode to the control's table and .eh_frame address,
    # with only the version or one encoding changed.
    ctrl_info = hdr_info["control"] or {}
    eh_va, _ = section_bytes(args.bin / "eh-hdr-control", ".eh_frame")
    check(
        ctrl_info.get("version") == 1 and ctrl_info.get("ptr_enc") == 0x1B
        and ctrl_info.get("table_enc") == 0x3B and ctrl_info.get("eh_frame") == eh_va,
        f"eh-hdr-control: unexpected header {ctrl_info}",
    )
    for name, field, want in (("version", "version", 2), ("pcrel", "table_enc", 0x1B), ("datarel", "ptr_enc", 0x3B)):
        info = hdr_info[name] or {}
        check(
            info == {**ctrl_info, field: want},
            f"eh-hdr-{name}: expected the control header with {field}={want:#x}, got {info}",
        )
    tomb_info = hdr_info["tombstone"] or {}
    tomb_fields = ("version", "ptr_enc", "table_enc", "eh_frame", "count", "room")
    check(
        {k: tomb_info.get(k) for k in tomb_fields} == {k: ctrl_info.get(k) for k in tomb_fields},
        f"eh-hdr-tombstone: header metadata differs from eh-hdr-control: {tomb_info}",
    )
    # The patcher must leave the records and code that a fallback scan reads
    # exactly as in the control.
    ctrl_sections = {sec: section_bytes(args.bin / "eh-hdr-control", sec) for sec in (".eh_frame", ".text")}
    for name in hdr_names[1:]:
        for sec, contents in ctrl_sections.items():
            check(contents[1] and section_bytes(args.bin / f"eh-hdr-{name}", sec) == contents,
                  f"eh-hdr-{name}: {sec} differs from eh-hdr-control")
    hdr_ids = set()
    for name in hdr_tables:
        binary = args.bin / f"eh-hdr-{name}"
        build_id = re.search(r"Build ID: ([0-9a-f]+)", subprocess.check_output(["readelf", "-n", binary], text=True))
        hdr_ids.add(build_id[1] if build_id else None)
        check(subprocess.run([binary, "1"], capture_output=True).returncode == 0, f"{binary}: smoke run failed")
    check(None not in hdr_ids and len(hdr_ids) == len(hdr_tables), f"eh-hdr-*: expected distinct build IDs, got {hdr_ids}")

    # eh-tombstone-{control,far}: place a CFI-less FP bridge past hdr_va + i32::MAX
    # so lookup hits the trailing (i32::MAX, 0) tombstone in eh-tombstone-far.
    t_ctrl = args.bin / "eh-tombstone-control"
    t_far = args.bin / "eh-tombstone-far"
    t_syms = function_ranges(t_ctrl)
    t_hdr_va, _ = section_bytes(t_ctrl, ".eh_frame_hdr")
    t_bridge_lo, t_bridge_hi = t_syms["bridge"]
    check(
        t_bridge_lo >= 0x80500000 and t_bridge_lo > t_hdr_va + 0x7FFF_FFFF,
        f"{t_ctrl}: bridge {t_bridge_lo:#x} must exceed 0x80500000 and {t_hdr_va + 0x7FFF_FFFF:#x}",
    )
    t_bridge_fdes = [
        (lo, hi) for lo, hi, _, _ in frame_tables(t_ctrl)
        if lo < t_bridge_hi and hi > t_bridge_lo
    ]
    check(not t_bridge_fdes, f"{t_ctrl}: unexpected FDE covering bridge: {t_bridge_fdes}")
    t_bridge_asm = disassemble(t_ctrl, "bridge")
    check(
        re.search(r"\bpush\s+%rbp\b", t_bridge_asm) and re.search(r"\bmov\s+%rsp,%rbp\b", t_bridge_asm),
        f"{t_ctrl}: bridge must establish a frame pointer",
    )
    t_ctrl_count, t_ctrl_entries, t_ctrl_room = eh_hdr_table(t_ctrl)
    t_far_count, t_far_entries, t_far_room = eh_hdr_table(t_far)
    t_locs = [loc for loc, _ in t_ctrl_entries[:-1]]
    check(
        t_ctrl_count == t_ctrl_room
        and t_ctrl_entries == sorted(t_ctrl_entries)
        and t_ctrl_entries[-1][0] == t_syms["tombstone_pad"][0]
        and all(t_syms[s][0] in t_locs for s in ("main", "outer", "leaf")),
        f"{t_ctrl}: unexpected .eh_frame_hdr layout {t_ctrl_entries}",
    )
    check(
        t_far_count == t_ctrl_count
        and t_far_room == t_ctrl_room
        and t_far_entries == t_ctrl_entries[:-1] + [(t_hdr_va + 0x7FFF_FFFF, t_hdr_va)],
        f"{t_far}: unexpected tombstone table {t_far_entries}",
    )
    for sec in (".eh_frame", ".text", ".far_text"):
        ctrl_sec = section_bytes(t_ctrl, sec)
        check(ctrl_sec[1] and section_bytes(t_far, sec) == ctrl_sec, f"{t_far}: {sec} differs from {t_ctrl}")
    t_ids = set()
    for b in (t_ctrl, t_far):
        bid = re.search(r"Build ID: ([0-9a-f]+)", subprocess.check_output(["readelf", "-n", b], text=True))
        t_ids.add(bid[1] if bid else None)
        check(subprocess.run([b, "1"], capture_output=True).returncode == 0, f"{b}: smoke run failed")
    check(None not in t_ids and len(t_ids) == 2, f"eh-tombstone-*: expected distinct build IDs, got {t_ids}")

    # Keep the global symbol ahead of its weak alias in .symtab. A broken
    # size fixup gives the entire range to the last alias at that address.
    for name, size in (("alias-zero", 0), ("alias-sized", len(ALIAS_SPIN))):
        binary = args.bin / name
        symbols = subprocess.check_output(["readelf", "-Ws", binary], text=True)
        aliases = [
            (int(addr, 16), int(length), binding, symbol)
            for addr, length, binding, symbol in re.findall(
                r"\d+: (\w+)\s+(\d+) FUNC\s+(\w+)\s+DEFAULT\s+\d+ (spin|weak_spin)$", symbols, re.M
            )
        ]
        check(aliases == [(ALIAS_SPIN.start, size, "GLOBAL", "spin"),
                          (ALIAS_SPIN.start, size, "WEAK", "weak_spin")],
              f"{binary}: unexpected spin aliases {aliases}")
        check(function_ranges(binary)["_start"][0] == ALIAS_SPIN.stop,
              f"{binary}: _start does not immediately follow spin")
        check(subprocess.run([binary]).returncode == 0, f"{binary}: smoke run failed")
    check(section_bytes(args.bin / "alias-zero", ".text") == section_bytes(args.bin / "alias-sized", ".text"),
          "alias variants differ in .text")

    # frame-lld-{near,id32,wide,far}: separate build-ID length and table width (sdata8) from a >4 GiB base.
    near_text = section_bytes(args.bin / "frame-lld-near", ".text")
    near_eh = section_bytes(args.bin / "frame-lld-near", ".eh_frame")
    near_hdr = section_bytes(args.bin / "frame-lld-near", ".eh_frame_hdr")
    near_info = eh_hdr_info(args.bin / "frame-lld-near") or {}
    id32_hex = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
    frame_ids = set()
    for name, want_ptr, want_tbl, want_va in (
        ("near", 0x1B, 0x3B, 0x401000),
        ("id32", 0x1B, 0x3B, 0x401000),
        ("wide", 0x1B, 0x3C, 0x401000),
        ("far", 0x1C, 0x3C, 0x100401000),
    ):
        binary = args.bin / f"frame-lld-{name}"
        info = eh_hdr_info(binary) or {}
        eh_va, eh_bytes = section_bytes(binary, ".eh_frame")
        text_va, text_bytes = section_bytes(binary, ".text")
        syms = function_ranges(binary)
        want_locs = sorted(syms[s][0] for s in ("_start", "middle", "spin"))
        entries = info.get("entries", [])
        check(
            info.get("version") == 1
            and info.get("ptr_enc") == want_ptr
            and info.get("table_enc") == want_tbl
            and info.get("count") == 3
            and info.get("room") == 3
            and info.get("eh_frame") == eh_va
            and entries == sorted(entries)
            and [loc for loc, _ in entries] == want_locs
            and all(eh_va <= fde < eh_va + len(eh_bytes) for _, fde in entries),
            f"{binary}: unexpected .eh_frame_hdr {info}",
        )
        check(
            text_va == want_va and text_bytes and text_bytes == near_text[1],
            f"{binary}: unexpected .text address {text_va:#x} or bytes",
        )
        if name == "wide":
            check((text_va, text_bytes) == near_text, f"{binary}: .text differs from frame-lld-near")
        if name == "id32":
            check((text_va, text_bytes) == near_text, f"{binary}: .text differs from frame-lld-near")
            check(
                len(eh_bytes) == len(near_eh[1])
                and frame_tables(binary) == frame_tables(args.bin / "frame-lld-near"),
                f"{binary}: .eh_frame differs from frame-lld-near",
            )
            id32_hdr_bytes = section_bytes(binary, ".eh_frame_hdr")[1]
            check(
                len(id32_hdr_bytes) == len(near_hdr[1])
                and [(loc, fde - eh_va) for loc, fde in entries]
                == [(loc, fde - near_eh[0]) for loc, fde in near_info.get("entries", [])],
                f"{binary}: .eh_frame_hdr entries differ from frame-lld-near",
            )
        # Older llvm-readelf rejects sdata8 headers. Compare the decoded
        # index directly with the PCs and offsets of the actual FDEs.
        frames = subprocess.check_output(["readelf", "-wfN", binary], text=True)
        fdes = sorted(
            (int(pc, 16), eh_va + int(off, 16))
            for off, pc in re.findall(
                r"^([0-9a-f]+) \w+ \w+ FDE cie=\w+ pc=([0-9a-f]+)", frames, re.M
            )
        )
        check(entries == fdes, f"{binary}: index {entries} disagrees with FDEs {fdes}")
        build_id = re.search(r"Build ID: ([0-9a-f]+)", subprocess.check_output(["readelf", "-n", binary], text=True))
        if name == "near":
            check(build_id and len(build_id[1]) == 40, f"{binary}: expected a 20-byte build ID")
        elif name == "id32":
            check(build_id and build_id[1] == id32_hex, f"{binary}: expected 32-byte build ID {id32_hex}, got {build_id[1] if build_id else None}")
        frame_ids.add(build_id[1] if build_id else None)
        check(subprocess.run([binary], capture_output=True).returncode == 0, f"{binary}: smoke run failed")
    check(None not in frame_ids and len(frame_ids) == 4, f"frame-lld-*: expected distinct build IDs, got {frame_ids}")

    # same-address-{a,b} and same-address-debugframe-{a,b}: identical hot range
    # with distinct frame sizes and distinct unwind tables.
    for prefix, debug_only in (("same-address", False), ("same-address-debugframe", True)):
        hot_ranges = set()
        cfa_rules = {}
        ids = set()
        for variant in ("a", "b"):
            binary = args.bin / f"{prefix}-{variant}"
            hot_va, hot_bytes = section_bytes(binary, "hot")
            check(hot_va and hot_bytes, f"{binary}: missing hot section")
            hot_ranges.add((hot_va, len(hot_bytes)))
            syms = function_ranges(binary)
            spin_name = f"spin_{variant}"
            caller_name = f"caller_{variant}"
            check(
                spin_name in syms and syms[spin_name][0] == hot_va and caller_name in syms,
                f"{binary}: expected {spin_name} at {hot_va:#x} and {caller_name}",
            )
            res = subprocess.run([binary, "1"], capture_output=True, text=True, check=False)
            out_parts = res.stdout.strip().split()
            check(
                res.returncode == 0
                and len(out_parts) == 3
                and int(out_parts[1], 16) == hot_va
                and int(out_parts[2], 16) == hot_va + len(hot_bytes),
                f"{binary}: unexpected smoke run output {res.stdout!r} (rc={res.returncode})",
            )
            build_id = re.search(r"Build ID: ([0-9a-f]+)", subprocess.check_output(["readelf", "-n", binary], text=True))
            ids.add(build_id[1] if build_id else None)
            frames = subprocess.check_output(["readelf", "--debug-dump=frames-interp", binary], text=True)
            eh_text, dbg_marker, dbg_text = frames.partition("Contents of the .debug_frame section:")
            eh_tables = parse_frames(eh_text)
            dbg_tables = parse_frames(dbg_text) if dbg_marker else []
            if debug_only:
                check(
                    not columns_at(eh_tables, syms[spin_name][0])
                    and not columns_at(eh_tables, syms[caller_name][0]),
                    f"{binary}: unexpected .eh_frame FDE for {spin_name} or {caller_name}",
                )
                check(
                    bool(columns_at(dbg_tables, syms[spin_name][0]))
                    and bool(columns_at(dbg_tables, syms[caller_name][0])),
                    f"{binary}: missing .debug_frame FDE for {spin_name} or {caller_name}",
                )
                active_tables = dbg_tables
            else:
                check(
                    bool(columns_at(eh_tables, syms[spin_name][0]))
                    and bool(columns_at(eh_tables, syms[caller_name][0])),
                    f"{binary}: missing .eh_frame FDE for {spin_name} or {caller_name}",
                )
                active_tables = eh_tables
            cfa_offsets = []
            for start, end, cols, rows in active_tables:
                if start <= hot_va < end and "CFA" in cols:
                    idx = cols.index("CFA")
                    for _addr, rules in rows:
                        if idx < len(rules):
                            m_off = re.fullmatch(r"rsp\+(\d+)", rules[idx])
                            if m_off:
                                cfa_offsets.append(int(m_off[1]))
            cfa_rules[variant] = max(cfa_offsets) if cfa_offsets else None
            check(
                cfa_rules[variant] is not None and cfa_rules[variant] > 8,
                f"{binary}: expected allocated rsp+N (N>8) CFA in {spin_name}, got {cfa_offsets!r}",
            )
        check(len(hot_ranges) == 1, f"{prefix}: hot range differs between a and b: {hot_ranges}")
        check(cfa_rules.get("a") != cfa_rules.get("b"), f"{prefix}: identical body CFA offsets: {cfa_rules}")
        check(None not in ids and len(ids) == 2, f"{prefix}: expected distinct build IDs, got {ids}")

    d64 = args.bin / "cfi-dwarf64"
    d64_eh, _, d64_dbg = subprocess.check_output(["objdump", "-WFN", d64], text=True).partition(
        "Contents of the .debug_frame section:"
    )
    d64_bridge = function_ranges(d64)["bridge"]
    check(
        "ffffffffffffffff CIE" in d64_dbg
        and any(
            int(lo, 16) <= d64_bridge[0] and d64_bridge[1] <= int(hi, 16)
            for lo, hi in re.findall(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", d64_dbg)
        )
        and not any(
            int(lo, 16) <= d64_bridge[0] and d64_bridge[1] <= int(hi, 16)
            for lo, hi in re.findall(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", d64_eh)
        ),
        f"{d64}: expected bridge covered only by a 64-bit DWARF .debug_frame CIE/FDE",
    )
    check(subprocess.run([d64, "1"], capture_output=True).returncode == 0, f"{d64}: smoke run failed")

    # Verify cfi-expr-edge (branching/shuffling DWARF exprs, PIE DW_OP_addr, exotic CFA opcodes).
    expr_bin = args.bin / "cfi-expr-edge"
    expr_syms = function_ranges(expr_bin)
    expr_frames = subprocess.check_output(["readelf", "-wfN", expr_bin], text=True)

    bra_blk = fde_block(expr_frames, *expr_syms["cfi_expr_bra"])
    for token in ("DW_OP_bra:", "DW_OP_skip:", "DW_OP_rot", "DW_OP_pick:"):
        check(token in bra_blk, f"{expr_bin}: cfi_expr_bra FDE missing {token}")
    addr_blk = fde_block(expr_frames, *expr_syms["cfi_expr_addr"])
    for token in ("DW_OP_addr:", "DW_OP_deref"):
        check(token in addr_blk, f"{expr_bin}: cfi_expr_addr FDE missing {token}")
    exo_blk = fde_block(expr_frames, *expr_syms["cfi_cfa_exotic"])
    for token in (
        "DW_CFA_advance_loc2:",
        "DW_CFA_def_cfa_sf:",
        "DW_CFA_def_cfa_offset_sf:",
        "DW_CFA_GNU_args_size:",
        "DW_CFA_GNU_negative_offset_extended:",
    ):
        check(token in exo_blk, f"{expr_bin}: cfi_cfa_exotic FDE missing {token}")
    exo_call = re.search(
        r"^\s*([0-9a-f]+):\s+callq?\s+[0-9a-f]+ <spin>$",
        disassemble(expr_bin, "cfi_cfa_exotic"),
        re.M,
    )
    exo_row = frame_row(expr_bin, int(exo_call[1], 16)) if exo_call else []
    check(
        len(exo_row) >= 2 and exo_row[0] == "rsp+48" and "c+8" in exo_row,
        f"{expr_bin}: cfi_cfa_exotic at call spin expected CFA rsp+48 and rbp=c+8, got {exo_row}",
    )
    for sc in ("expr_bra", "expr_addr", "cfa_exotic"):
        res = subprocess.run([expr_bin, "1", sc], capture_output=True, text=True)
        check(res.returncode == 0, f"{expr_bin} {sc}: {res.stderr.strip()}")

    # cfi-expr-edge-split: .debug_frame moves to a .gnu_debuglink sidecar whose
    # .rodata is NOBITS, so DW_OP_addr + DW_OP_deref must still read the executable.
    expr_split = args.bin / "cfi-expr-edge-split"
    expr_split_dbg = args.bin / "cfi-expr-edge-split.debug"
    expr_ids = {}
    for p in (args.bin / "cfi-expr-edge", expr_split, expr_split_dbg):
        m_bid = re.search(r"Build ID: ([0-9a-f]+)", subprocess.check_output(["readelf", "-n", p], text=True))
        expr_ids[p] = m_bid[1] if m_bid else None
    check(
        expr_ids[expr_split] is not None
        and expr_ids[expr_split] != expr_ids[args.bin / "cfi-expr-edge"]
        and expr_ids[expr_split] == expr_ids[expr_split_dbg],
        f"{expr_split}: expected distinct build ID matching {expr_split_dbg.name}, got {expr_ids}",
    )
    split_secs = subprocess.check_output(["readelf", "-WS", expr_split], text=True)
    split_dbg_secs = subprocess.check_output(["readelf", "-WS", expr_split_dbg], text=True)
    check(
        re.search(r"\]\s+\.rodata\s+PROGBITS\b", split_secs)
        and ".debug_frame" not in split_secs,
        f"{expr_split}: expected PROGBITS .rodata and no embedded .debug_frame",
    )
    check(
        re.search(r"\]\s+\.rodata\s+NOBITS\b", split_dbg_secs)
        and ".debug_frame" in split_dbg_secs,
        f"{expr_split_dbg}: expected NOBITS .rodata and .debug_frame",
    )
    split_link = subprocess.check_output(["readelf", "-wkN", expr_split], text=True)
    split_crc = re.search(r"CRC value:\s+(0x[0-9a-f]+)", split_link)
    check(
        expr_split_dbg.name in split_link
        and split_crc is not None
        and int(split_crc[1], 16) == zlib.crc32(expr_split_dbg.read_bytes()),
        f"{expr_split}: missing or mismatched .gnu_debuglink CRC for {expr_split_dbg.name}",
    )
    split_syms = function_ranges(expr_split)
    split_dbg_frames = subprocess.check_output(["objdump", "-WFN", expr_split_dbg], text=True)
    addr_lo, addr_hi = split_syms["cfi_expr_addr"]
    check(
        any(
            int(lo, 16) <= addr_lo and addr_hi <= int(hi, 16)
            for lo, hi in re.findall(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", split_dbg_frames)
        ),
        f"{expr_split_dbg}: missing .debug_frame FDE covering cfi_expr_addr",
    )
    res = subprocess.run([expr_split, "1", "expr_addr"], capture_output=True, text=True)
    check(res.returncode == 0, f"{expr_split} expr_addr: {res.stderr.strip()}")

    # Verify cfi-encoding-edge (CIE encodings, DW_CFA_restore, DWARF expr bounds).
    enc_bin = args.bin / "cfi-encoding-edge"
    enc_syms = function_ranges(enc_bin)
    enc_frames = subprocess.check_output(["readelf", "-wfN", enc_bin], text=True)
    rest_blk = fde_block(enc_frames, *enc_syms["cfi_restore_inner"])
    check("DW_CFA_restore: r6 (rbp)" in rest_blk, f"{enc_bin}: cfi_restore_inner FDE missing DW_CFA_restore rbp")
    rest_call = re.search(
        r"^\s*([0-9a-f]+):\s+callq?\s+[0-9a-f]+ <spin>$",
        disassemble(enc_bin, "cfi_restore_inner"),
        re.M,
    )
    rest_row = frame_row(enc_bin, int(rest_call[1], 16)) if rest_call else []
    check(
        rest_row and rest_row[0] == "rsp+48",
        f"{enc_bin}: cfi_restore_inner at call spin expected CFA rsp+48, got {rest_row}",
    )
    for fn in (
        "cfi_expr_loop_ok",
        "cfi_expr_skip_end",
        "cfi_expr_steps_over",
        "cfi_expr_stack_mid",
        "cfi_expr_stack_over",
    ):
        blk = fde_block(enc_frames, *enc_syms[fn])
        check("DW_CFA_def_cfa_expression" in blk, f"{enc_bin}: {fn} FDE missing DW_CFA_def_cfa_expression")
    check(
        enc_syms["cfi_sdata2"][0] < 0x8000,
        f"{enc_bin}: cfi_sdata2 address {enc_syms['cfi_sdata2'][0]:#x} exceeds signed 16-bit range",
    )
    for token in (
        'Augmentation:          "eh"',
        'Augmentation:          "zPR"',
        "Augmentation data:     01 00 00",
        "Augmentation data:     0a",
        "Augmentation data:     50",
    ):
        check(token in enc_frames, f"{enc_bin}: missing {token} in unwind tables")
    # Directly verify the DW_EH_PE_aligned FDE sits at 4 mod 8 inside .debug_frame
    # with a 4-byte zero pad followed by cfi_aligned's exact 8-byte start address
    # (GNU readelf mis-decodes aligned FDEs while libdw decodes them correctly).
    enc_secs = subprocess.check_output(["readelf", "-WS", enc_bin], text=True)
    m_dbg = re.search(
        r"^\s*\[\s*\d+\]\s+\.debug_frame\s+\S+\s+[0-9a-f]+\s+([0-9a-f]+)\s+([0-9a-f]+)",
        enc_secs,
        re.M,
    )
    if m_dbg:
        dbg_off, dbg_sz = int(m_dbg[1], 16), int(m_dbg[2], 16)
        dbg_data = enc_bin.read_bytes()[dbg_off : dbg_off + dbg_sz]
        al_cie = dbg_data.find(b"zR\x00\x01\x78\x10\x01\x50")
        check(al_cie >= 9, f"{enc_bin}: missing DW_EH_PE_aligned CIE in .debug_frame")
        if al_cie >= 9:
            cie_start = al_cie - 9
            cie_len = int.from_bytes(dbg_data[cie_start : cie_start + 4], "little")
            fde_off = cie_start + 4 + cie_len
            fde_pad = dbg_data[fde_off + 8 : fde_off + 12]
            fde_pc = int.from_bytes(dbg_data[fde_off + 12 : fde_off + 20], "little")
            check(
                fde_off % 8 == 4 and fde_pad == b"\x00\x00\x00\x00" and fde_pc == enc_syms["cfi_aligned"][0],
                f"{enc_bin}: aligned FDE at off={fde_off:#x} pad={fde_pad.hex()} pc={fde_pc:#x}, "
                f"expected 4-mod-8 zero-padded pc={enc_syms['cfi_aligned'][0]:#x}",
            )
    else:
        errors.append(f"{enc_bin}: missing .debug_frame section")
    for fn, tokens in (
        ("cfi_expr_mod", (
            "DW_CFA_def_cfa_expression (DW_OP_breg7 (rsp): 0; DW_OP_const1s: -4; "
            "DW_OP_const1u: 52; DW_OP_mod; DW_OP_plus_uconst: 36; DW_OP_plus)",
        )),
        ("cfi_expr_div_zero", ("DW_OP_lit0; DW_OP_div",)),
        ("cfi_expr_mod_zero", ("DW_OP_lit0; DW_OP_mod",)),
        ("cfi_data_align_inner", (
            "DW_CFA_offset_extended_sf: r6 (rbp) at cfa-16",
            "DW_CFA_def_cfa_offset_sf: 48",
        )),
        ("cfi_unaligned_cfa", (
            "DW_CFA_expression: r16 (rip)",
        )),
    ):
        blk = fde_block(enc_frames, *enc_syms[fn])
        for token in tokens:
            check(token in blk, f"{enc_bin}: {fn} FDE missing {token}")
    unaligned_blk = fde_block(enc_frames, *enc_syms["cfi_unaligned_cfa"])
    check(
        re.search(r"DW_OP_breg7 \(rsp\): 1(?:\D|$)", unaligned_blk) is not None,
        f"{enc_bin}: cfi_unaligned_cfa FDE missing exact DW_OP_breg7 (rsp): 1",
    )
    unaligned_pc = unwind_pc(enc_bin, "cfi_unaligned_cfa")
    unaligned_cols = frame_columns(enc_bin, unaligned_pc) if unaligned_pc is not None else {}
    check(
        unaligned_cols.get("ra") == "exp",
        f"{enc_bin}: cfi_unaligned_cfa at call spin expected expression ra rule, got {unaligned_cols}",
    )
    unaligned_res = subprocess.run([enc_bin, "1", "unaligned_cfa"], capture_output=True, text=True)
    check(unaligned_res.returncode == 0, f"{enc_bin} unaligned_cfa: {unaligned_res.stderr.strip()}")
    # The expression must be the CFA rule where spin's caller is unwound.
    for fn in ("cfi_expr_mod", "cfi_expr_div_zero", "cfi_expr_mod_zero"):
        pc = unwind_pc(enc_bin, fn)
        cols = frame_columns(enc_bin, pc) if pc is not None else {}
        check(cols.get("CFA") == "exp", f"{enc_bin}: {fn} at call spin expected an expression CFA, got {cols}")
    # Each function must use its own CIE, with the field and return address
    # rule the scenario is about.
    for fn, tokens in (
        ("cfi_code_align", (
            "Code alignment factor: 4", "Data alignment factor: -8", "Return address column: 16",
            "DW_CFA_offset: r16 (rip) at cfa-8",
        )),
        ("cfi_ra_column", (
            "Code alignment factor: 1", "Data alignment factor: -8", "Return address column: 11",
            "DW_CFA_offset: r11 (r11) at cfa-8",
        )),
        ("cfi_data_align_inner", (
            "Code alignment factor: 1", "Data alignment factor: 8", "Return address column: 16",
            "DW_CFA_offset_extended_sf: r16 (rip) at cfa-8",
        )),
    ):
        cie = cie_block(enc_frames, *enc_syms[fn])
        for token in tokens:
            check(token in cie, f"{enc_bin}: {fn} CIE missing {token}")
    ra_frames = cie_block(enc_frames, *enc_syms["cfi_ra_column"]) + fde_block(enc_frames, *enc_syms["cfi_ra_column"])
    for token in ("r16", "DW_CFA_undefined", "DW_CFA_same_value", "DW_CFA_register"):
        check(token not in ra_frames, f"{enc_bin}: cfi_ra_column CIE or FDE must not contain {token}")
    # Where the caller of spin is unwound (return address minus one), the
    # scaled and signed rules must give the real frame size and the return
    # address at CFA-8 in the CIE's return address column, and data_align
    # must save %rbp below the CFA.
    for fn in ("cfi_code_align", "cfi_ra_column", "cfi_data_align_inner"):
        pc = unwind_pc(enc_bin, fn)
        cols = frame_columns(enc_bin, pc) if pc is not None else {}
        want = {"CFA": "rsp+48", "ra": "c-8"}
        if fn == "cfi_data_align_inner":
            want["rbp"] = "c-16"
        check(
            all(cols.get(name) == rule for name, rule in want.items()),
            f"{enc_bin}: {fn} at call spin expected {want}, got {cols}",
        )
    # cie_v3: a version 3 CIE whose return address column is the padded
    # ULEB128 0x90 0x00 (16).
    v3_cie = cie_block(enc_frames, *enc_syms["cfi_cie_v3"])
    check(
        "Version:               3" in v3_cie and "Return address column: 16" in v3_cie,
        f"{enc_bin}: cfi_cie_v3 needs a version 3 CIE with return address column 16, got {v3_cie!r}",
    )
    eh_va, eh_data = section_bytes(enc_bin, ".eh_frame")
    check(
        b"\x03zR\x00\x01\x78\x90\x00\x01\x1b" in eh_data,
        f"{enc_bin}: missing the padded ULEB128 return address column in the version 3 CIE",
    )
    # extended: the FDE starts with DW_CFA_offset_extended %rip, advances only
    # with DW_CFA_advance_loc4 and marks %rbp restored before the call.
    ex_lo, ex_hi = enc_syms["cfi_extended_inner"]
    ex_fde = re.search(rf"^([0-9a-f]+) [0-9a-f]+ [0-9a-f]+ FDE cie=[0-9a-f]+ pc=0*{ex_lo:x}\.\.0*{ex_hi:x}$",
                       enc_frames, re.M)
    ex_insns = b""
    if ex_fde:
        off = int(ex_fde[1], 16)
        length = int.from_bytes(eh_data[off : off + 4], "little")
        ex_insns = eh_data[off + 17 : off + 4 + length]
    check(
        ex_insns.startswith(b"\x05\x10\x01\x04") and ex_insns.count(b"\x06\x06") == 1
        and [ex_insns[i] for i in (3, 13, 20, 27, 34)] == [4] * 5,
        f"{enc_bin}: unexpected cfi_extended_inner FDE instructions {ex_insns.hex()}",
    )
    ex_blk = fde_block(enc_frames, ex_lo, ex_hi)
    for token in (
        "DW_CFA_offset_extended: r16 (rip) at cfa-8",
        "DW_CFA_offset_extended: r6 (rbp) at cfa-16",
        "DW_CFA_restore_extended: r6 (rbp)",
    ):
        check(token in ex_blk, f"{enc_bin}: cfi_extended_inner FDE missing {token}")
    check("r16" not in cie_block(enc_frames, ex_lo, ex_hi),
          f"{enc_bin}: cfi_extended_inner CIE must not give a %rip rule")
    ex_code = disassemble(enc_bin, "cfi_extended_inner")
    check(
        re.search(r"movq\s+\$0x0,0x20\(%rsp\)\n.*\bcall\s+[0-9a-f]+ <spin>\n.*\bmov\s+%rbp,0x20\(%rsp\)", ex_code),
        f"{enc_bin}: cfi_extended_inner must clear the saved %rbp slot across spin",
    )
    for fn, want in (
        ("cfi_cie_v3", {"CFA": "rsp+48", "ra": "c-8"}),
        ("cfi_extended_inner", {"CFA": "rsp+48", "ra": "c-8", "rbp": "u"}),
    ):
        pc = unwind_pc(enc_bin, fn)
        cols = frame_columns(enc_bin, pc) if pc is not None else {}
        check(
            all(cols.get(name) == rule for name, rule in want.items()),
            f"{enc_bin}: {fn} at call spin expected {want}, got {cols}",
        )
    for sc in (
        "restore",
        "loop_ok",
        "skip_end",
        "steps_over",
        "stack_mid",
        "stack_over",
        "eh_aug",
        "zpr_uleb",
        "sdata2",
        "aligned",
        "expr_mod",
        "div_zero",
        "mod_zero",
        "code_align",
        "ra_column",
        "data_align",
        "cie_v3",
        "extended",
    ):
        res = subprocess.run([enc_bin, "1", sc], capture_output=True, text=True)
        check(res.returncode == 0, f"{enc_bin} {sc}: {res.stderr.strip()}")

    # Verify cfi-reg-expr (DW_CFA_expression/val_expression for rip/rbp, signed expr ops, multi-hop DW_CFA_register).
    reg_bin = args.bin / "cfi-reg-expr"
    reg_syms = function_ranges(reg_bin)
    reg_frames = subprocess.check_output(["readelf", "-wfN", reg_bin], text=True)
    rip_blk = fde_block(reg_frames, *reg_syms["cfi_expr_rip"])
    for token in (
        "DW_CFA_expression: r16 (rip)",
        "DW_OP_bregx:",
        "DW_OP_consts:",
        "DW_OP_abs",
        "DW_OP_neg",
        "DW_OP_div",
        "DW_OP_shra",
        "DW_OP_lt",
    ):
        check(token in rip_blk, f"{reg_bin}: cfi_expr_rip FDE missing {token}")
    vrip_blk = fde_block(reg_frames, *reg_syms["cfi_val_expr_rip"])
    for token in ("DW_CFA_val_expression: r16 (rip)", "DW_OP_deref", "DW_OP_xor"):
        check(token in vrip_blk, f"{reg_bin}: cfi_val_expr_rip FDE missing {token}")
    vreg_blk = fde_block(reg_frames, *reg_syms["cfi_val_expr_reg"])
    for token in ("DW_CFA_val_expression: r6 (rbp)", "DW_OP_breg12"):
        check(token in vreg_blk, f"{reg_bin}: cfi_val_expr_reg FDE missing {token}")
    vop_blk = fde_block(reg_frames, *reg_syms["cfi_val_expr_reg_opreg"])
    for token in ("DW_CFA_val_expression: r6 (rbp)", "DW_OP_reg12"):
        check(token in vop_blk, f"{reg_bin}: cfi_val_expr_reg_opreg FDE missing {token}")
    mid_blk = fde_block(reg_frames, *reg_syms["cfi_reg_chain_mid"])
    in_blk = fde_block(reg_frames, *reg_syms["cfi_reg_chain_inner"])
    check("DW_CFA_register: r6 (rbp) in r12 (r12)" in mid_blk, f"{reg_bin}: cfi_reg_chain_mid missing DW_CFA_register rbp->r12")
    check(
        "DW_CFA_register: r12 (r12) in r13 (r13)" in in_blk
        and "DW_CFA_register: r16 (rip) in r14 (r14)" in in_blk,
        f"{reg_bin}: cfi_reg_chain_inner missing DW_CFA_register r12->r13 or rip->r14",
    )
    for sc in ("expr_rip", "val_expr_rip", "val_expr_reg", "val_expr_reg_opreg", "reg_chain"):
        res = subprocess.run([reg_bin, "1", sc], capture_output=True, text=True)
        check(res.returncode == 0, f"{reg_bin} {sc}: {res.stderr.strip()}")

    # Verify noreturn-end places call noreturn_spin at the exact end of noreturn_caller before dummy_after.
    nr_bin = args.bin / "noreturn-end"
    nr_syms = function_ranges(nr_bin)
    nr_raw = subprocess.check_output(["objdump", "-d", "--disassemble=noreturn_caller", nr_bin], text=True)
    nr_call = re.search(
        r"^\s*([0-9a-f]+):\s+((?:[0-9a-f]{2}\s+)+)callq?\s+[0-9a-f]+ <noreturn_spin>$",
        nr_raw,
        re.M,
    )
    nr_len = len(nr_call[2].split()) if nr_call else 0
    check(
        nr_call is not None
        and "dummy_after" in nr_syms
        and int(nr_call[1], 16) + nr_len == nr_syms["noreturn_caller"][1] == nr_syms["dummy_after"][0],
        f"{nr_bin}: expected noreturn_caller return PC to land on byte 0 of dummy_after",
    )
    check(subprocess.run([nr_bin, "1"], capture_output=True).returncode == 0, f"{nr_bin}: smoke run failed")

    # Verify fp-altstack (CFI-less FP across non-monotonic stack switch) and its CFI control.
    for name, expect_cfi in (("fp-altstack", False), ("fp-altstack-control", True)):
        b = args.bin / name
        syms = function_ranges(b)
        fdes = frame_entries(b)
        for fn in ("alt_spin", "high_bridge", "mid_caller", "switch_call"):
            lo, hi = syms[fn]
            covered = any(s <= lo and hi <= e for s, e, _ in fdes)
            check(
                covered == expect_cfi,
                f"{b}: {fn} CFI coverage={covered}, expected {expect_cfi}",
            )
        check(subprocess.run([b, "1"], capture_output=True).returncode == 0, f"{b}: smoke run failed")

    # Verify inlines-cpp emits 4 concrete nested inline frames at the actual call instruction.
    inl = args.bin / "inlines-cpp"
    inl_raw = subprocess.check_output(["objdump", "-d", "--disassemble=_Z12inline_outerm", inl], text=True)
    inl_call = re.search(
        r"^\s*([0-9a-f]+):\s+((?:[0-9a-f]{2}\s+)+)callq?\s+[0-9a-f]+ <_Z11inline_leafm>$",
        inl_raw,
        re.M,
    )
    expected_inlines = [
        "inline_lv4(unsigned long)",
        "inline_lv3(unsigned long)",
        "inline_lv2(unsigned long)",
        "inline_lv1(unsigned long)",
        "inline_outer(unsigned long)",
    ]
    if inl_call:
        call_addr = int(inl_call[1], 16)
        call_len = len(inl_call[2].split())
        for probe_addr in (call_addr, call_addr + call_len - 1):
            lines = subprocess.check_output(
                ["addr2line", "-ifC", "-e", inl, f"{probe_addr:#x}"],
                text=True,
            ).splitlines()
            funcs = lines[0::2]
            check(
                funcs[: len(expected_inlines)] == expected_inlines,
                f"{inl}: addr2line at {probe_addr:#x} returned {funcs}, expected {expected_inlines}",
            )
    else:
        errors.append(f"{inl}: could not find call to _Z11inline_leafm inside _Z12inline_outerm")
    check(subprocess.run([inl, "1"], capture_output=True).returncode == 0, f"{inl}: smoke run failed")

    # uprobe-workload and uprobe-workload-lld: uprobe_target starts with the
    # nop10 that x86-64 kernels can optimize, under an FDE whose first row is
    # the entry state, and the uretprobe chain keeps each frame's call. With a
    # 20 KiB read-only segment, GNU ld keeps bias 0 while lld shifts RX vaddr.
    for up_name, want_bias in (
        ("uprobe-workload", lambda b: b == 0),
        ("uprobe-workload-lld", lambda b: b >= 0x1000 and b % 0x1000 == 0),
    ):
        check_uprobe_binary(args.bin / up_name, want_bias, check, errors)

    # apx-edge: the rules where spin's caller is unwound use %r16 (DWARF 130)
    # for the return address and as the CFA base. The program
    # exits with 77 without APX.
    apx = args.bin / "apx-edge"
    for fn, want, clobber in (
        ("apx_ra", {"CFA": "rsp+16", "ra": "r130"}, r"movq\s+\$0x0,0x8\(%rsp\)"),
        ("apx_cfa", {"CFA": "r130+0", "rbp": "c-16", "ra": "c-8"}, r"and\s+\$0xffffffffffffffc0,%rsp\n.*\n.*xor\s+%ebp,%ebp"),
    ):
        pc = unwind_pc(apx, fn)
        cols = frame_columns(apx, pc) if pc is not None else {}
        check(cols == want, f"{apx}: {fn} at call spin expected {want}, got {cols}")
        check(re.search(clobber + r"\n.*\bcall\s+[0-9a-f]+ <spin>", disassemble(apx, fn)),
              f"{apx}: {fn} must clobber the ordinary location before calling spin")
    # spin keeps %r16 and says so, since it is caller-saved.
    spin_lo, spin_hi = function_ranges(apx)["spin"]
    spin_cols = frame_columns(apx, spin_lo)
    check(spin_cols.get("r130") == "s" and not re.search(r"%r16\b", disassemble(apx, "spin")),
          f"{apx}: spin must leave %r16 alone with a same_value rule, got {spin_cols}")
    for sc in ("apx_ra", "apx_cfa"):
        res = subprocess.run([apx, "1", sc], capture_output=True, text=True)
        check(res.returncode in (0, 77), f"{apx} {sc}: {res.stderr.strip()}")

    # shstk-edge: marked for IBT and SHSTK, with the return address slot
    # cleared across spin in shstk_ra only.
    sh = args.bin / "shstk-edge"
    check("x86 feature: IBT, SHSTK" in subprocess.check_output(["readelf", "-n", sh], text=True),
          f"{sh}: missing the SHSTK property")
    # shstk_ra clears %rbx and the slot right before the call, and restores
    # the slot from the shadow stack entry RDSSP points to.
    shstk_seq = (r"xor\s+%ebx,%ebx\n.*movq\s+\$0x0,0x8\(%rsp\)\n.*\bcall\s+[0-9a-f]+ <spin>\n"
                 r".*xor\s+%ebx,%ebx\n.*rdsspq\s+%rbx\n(?:.*\n){2}.*mov\s+\(%rbx\),%rbx\n(?:.*\n){2}"
                 r".*mov\s+%rbx,0x8\(%rsp\)\n")
    for fn, cleared in (("shstk_control", False), ("shstk_ra", True)):
        code = disassemble(sh, fn)
        check(bool(re.search(shstk_seq, code)) == cleared
              and bool(re.search(r"movq\s+\$0x0,0x8\(%rsp\)", code)) == cleared,
              f"{sh}: {fn} return address slot cleared={not cleared}, expected {cleared}")
        pc = unwind_pc(sh, fn)
        cols = frame_columns(sh, pc) if pc is not None else {}
        check(cols.get("CFA") == "rsp+16" and cols.get("ra") == "c-8", f"{sh}: {fn} at call spin got {cols}")
    check(re.search(r"\bcall\s+[0-9a-f]+ <(?:raise|gsignal)", disassemble(sh, "shstk_signal")),
          f"{sh}: shstk_signal must call raise")
    for sc in ("shstk_control", "shstk_ra", "shstk_signal"):
        res = subprocess.run([sh, "1", sc, "any"], capture_output=True, text=True)
        check(res.returncode == 0, f"{sh} {sc}: {res.stderr.strip()}")

    # Decode .eh_frame with llvm-dwarfdump too and compare its rows with
    # readelf's, so that a check does not rest on one decoder. llvm-dwarfdump
    # cannot decode cfi-expr-edge (DW_CFA_GNU_negative_offset_extended) or
    # cfi-sized-aug (augmentation length), and GNU readelf cannot decode
    # cfi-pcrel-sleb (DW_EH_PE_sleb128), so they are not listed. The two
    # differ on the offset that DW_CFA_def_cfa_register keeps after a CFA
    # expression, which DWARF leaves undefined (cfi_def_cfa_after_expr).
    for name, skip in (
        ("c-gcc-O2", None), ("corner-gcc-O2", None), ("cfi-edge", "cfi_def_cfa_after_expr"),
        ("cfi-realign", None), ("cfi-realign-control", None), ("fp-chain", None), ("fp-chain-control", None),
        ("cfi-encoding-edge", None), ("cfi-reg-expr", None), ("cfi-cycle", None), ("fde-overlap", None),
        ("fde-nested", None), ("fallback-edge", None), ("sig-nested", None), ("noreturn-end", None),
        ("apx-edge", None), ("shstk-edge", None), ("uprobe-workload", None), ("uprobe-workload-lld", None),
        ("eh-hdr-control", None), ("eh-tombstone-control", None), ("clone-after", None),
    ):
        binary = args.bin / name
        readelf_rows = readelf_frame_rows(
            subprocess.check_output(["readelf", "--debug-dump=frames-interp", binary], text=True))
        dump = subprocess.run(["llvm-dwarfdump", "--eh-frame", binary], capture_output=True, text=True)
        # The option also dumps .debug_frame, whose hand-written CIEs in
        # cfi-encoding-edge llvm-dwarfdump cannot decode.
        check(dump.returncode == 0 or name == "cfi-encoding-edge",
              f"{binary}: llvm-dwarfdump failed: {dump.stderr.strip()}")
        llvm_rows = llvm_frame_rows(dump.stdout)
        lo, hi = function_ranges(binary)[skip] if skip else (0, 0)
        for rows in (*readelf_rows.values(), *llvm_rows.values()):
            for addr in [addr for addr in rows if lo <= addr < hi]:
                del rows[addr]
        compared, mismatches = compare_frame_rows(readelf_rows, llvm_rows)
        check(compared, f"{binary}: llvm-dwarfdump decoded no .eh_frame rows")
        for mismatch in mismatches:
            errors.append(f"{binary}: {mismatch}")

    cycle = args.bin / "cfi-cycle"
    code = disassemble(cycle, "cfi_self_cycle")
    saved_pc = re.search(r"\blea\s+.*\(%rip\),%rax\s+#\s+([0-9a-f]+)", code)
    if saved_pc:
        pc = int(saved_pc[1], 16)
        for address in (pc, pc - 1):
            check(
                frame_row(cycle, address) == ["rsp+0", "c+0"],
                f"{cycle}: {address:#x} does not select the self-cycle row",
            )
    else:
        errors.append(f"{cycle}: could not find the saved PC in cfi_self_cycle")

    for name in ("cfi-edge", "cfi-edge-debugframe"):
        binary = args.bin / name
        code = disassemble(binary, "cfi_reg_ra")
        call = re.search(r"^\s*([0-9a-f]+):\s+callq?\s+[0-9a-f]+ <spin>$", code, re.M)
        row = frame_row(binary, int(call[1], 16)) if call else []
        check(
            row[-1:] == ["r3"] or row[-2:] == ["r3", "(rbx)"],
            f"{binary}: cfi_reg_ra must recover RIP from rbx at spin, got {row}",
        )
        if call:
            before, after = code[:call.start()], code[call.end():]
            check(
                re.search(r"\bmovq?\s+\$0x0,0x8\(%rsp\)", before)
                and re.search(r"\bmovq?\s+%rbx,0x8\(%rsp\)", after),
                f"{binary}: cfi_reg_ra must clear the stack return address across spin",
            )
        ret = re.search(r"^\s*([0-9a-f]+):\s+retq?\s*$", code, re.M)
        row = frame_row(binary, int(ret[1], 16)) if ret else []
        check(
            row and row[0] == "rsp+8" and row[-1] == "c-8",
            f"{binary}: cfi_reg_ra must recover RIP from the stack at ret, got {row}",
        )

        code = disassemble(binary, "cfi_fde_boundary")
        call = re.search(r"^\s*([0-9a-f]+):\s+callq?\s+[0-9a-f]+ <fde_boundary_leaf>$", code, re.M)
        if call:
            return_pc = int(call[1], 16) + 5  # x86-64 direct near call
            check(
                frame_row(binary, return_pc - 1) == ["rsp+16", "c-8"]
                and frame_row(binary, return_pc) == ["rsp+8", "u"],
                f"{binary}: return PC must land in the decoy FDE",
            )
        else:
            errors.append(f"{binary}: could not find the FDE boundary call")

        code = disassemble(binary, "stack_dump_leaf")
        addresses = [int(pc, 16) for pc in re.findall(r"^\s*([0-9a-f]+):", code, re.M)]
        check(
            addresses and all(frame_row(binary, pc) == ["rsp+4096", "c-8"] for pc in addresses),
            f"{binary}: hot loop must recover RIP at byte 4088 of the dump",
        )

    for variant, expected in (("swap", ["rsp+16", "r13", "r12", "c-8"]),
                              ("stack", ["rsp+32", "c-16", "c-24", "c-8"])):
        binary = args.bin / f"cfi-register-{variant}"
        code = disassemble(binary, "shuffle_frame")
        call = re.search(r"^\s*([0-9a-f]+):\s+callq?\s+[0-9a-f]+ <leaf>$", code, re.M)
        row = frame_row(binary, int(call[1], 16)) if call else []
        # Some binutils versions append the register name in parentheses.
        check([field for field in row if not field.startswith("(")] == expected,
              f"{binary}: unexpected register recovery rules at the leaf call: {row}")

    hops = subprocess.check_output(
        [args.bin / "namespace-hops", (args.bin / "libns-hop.so").resolve()], text=True
    ).splitlines()
    maps = [line.split(maxsplit=6) for line in hops if line.startswith("map ")]
    check(len(maps) == 2 and maps[0][2] != maps[1][2] and maps[0][3] != maps[1][3]
          and maps[0][6] == maps[1][6], "namespace-hops: expected two instances of one DSO")
    check([line.split()[0] for line in hops if not line.startswith("map ")]
          == ["aaaa", "abab", "baba", "bbbb"], "namespace-hops: missing workload phase")

    ffi = args.bin / "ffi-callback"
    direct = subprocess.check_output([ffi, "sysv", "direct"])
    for abi in ("sysv", "ms"):
        check(subprocess.check_output([ffi, abi, "both"]) == direct,
              f"{ffi}: {abi} callback result differs from the direct call")

    binary = (args.bin / "dynamic-corner").resolve()
    headers = subprocess.check_output(["readelf", "-lW", binary], text=True)
    interpreter = re.search(r"Requesting program interpreter: ([^\]]+)", headers)
    if not interpreter:
        errors.append(f"{binary}: no ELF interpreter")
    else:
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "dynamic-corner").symlink_to(binary)
            for prefix in ([], [interpreter[1]]):
                command = [*prefix, "./dynamic-corner", "1"]
                result = subprocess.run(command, cwd=directory, capture_output=True, text=True)
                check(result.returncode == 0, f"{command}: {result.stderr.strip()}")

            nofile = (args.bin / "nofile").resolve()
            for prefix in ([], [interpreter[1]]):
                for case in ("nofile_memfd_dso", "nofile_memfd_exec", "nofile_memfd_exec_newid"):
                    command = [*prefix, nofile, "1", case]
                    result = subprocess.run(command, cwd=directory, capture_output=True, text=True)
                    check(result.returncode == 0, f"{command}: {result.stderr.strip()}")

            corner = (args.bin / "corner-gcc-O2").resolve()
            help_text = subprocess.run(
                [interpreter[1], "--help"], capture_output=True, text=True
            ).stdout
            if "--argv0" in help_text:
                options = ["--argv0", "/missing/corner"]
            else:
                options = []
            command = [interpreter[1], *options, corner, "1"]
            result = subprocess.run(command, cwd=directory, capture_output=True, text=True)
            check(result.returncode == 0, f"{command}: {result.stderr}")

            # Deny only the child's execv, leaving the parent's launch unaffected.
            shim = Path(directory) / "deny-exec.so"
            subprocess.run(
                ["gcc", "-shared", "-fPIC", "-x", "c", "-", "-o", shim],
                input="#include <errno.h>\nint execv(const char *p, char *const a[]) "
                      "{ errno = EACCES; return -1; }",
                text=True, check=True,
            )
            result = subprocess.run(
                [corner, "1"], env={**os.environ, "LD_PRELOAD": str(shim)},
                capture_output=True, text=True,
            )
            check(
                result.returncode != 0 and "execv:" in result.stderr,
                f"{corner}: expected failed child exec, got {result.returncode}: {result.stderr}",
            )

    ids = []
    for variant in ("a", "b"):
        plugin = args.bin / "plugins" / variant / "libplugin.so"
        if plugin.exists():
            notes = subprocess.check_output(["readelf", "-n", plugin], text=True)
            match = re.search(r"Build ID: ([0-9a-f]+)", notes)
            if match:
                ids.append(match[1])
    check(len(set(ids)) == 2, "same-basename plugins must have distinct build IDs")

    # Verify new x86-64 DWARF / CFI edge cases (val_offset, deref_size, def_cfa_after_expr, deep_state).
    for name in ("cfi-edge", "cfi-edge-debugframe"):
        binary = args.bin / name
        raw_frames = subprocess.check_output(["readelf", "-wf", binary], text=True)
        for token in (
            "DW_CFA_val_offset",
            "DW_CFA_val_offset_sf",
            "DW_OP_deref_size: 3",
            "DW_OP_deref_size: 5",
            "DW_CFA_def_cfa_register",
            "DW_CFA_remember_state",
        ):
            check(token in raw_frames, f"{binary}: missing {token} in unwind tables")

    cycle_frames = subprocess.check_output(["readelf", "-wf", args.bin / "cfi-cycle"], text=True)
    cycle_syms = subprocess.check_output(["readelf", "-Ws", args.bin / "cfi-cycle"], text=True)
    check("cfi_missing_cfa" in cycle_syms, "cfi-cycle: missing cfi_missing_cfa symbol")
    check("FDE" in cycle_frames, "cfi-cycle: missing FDE entries")

    # Verify DW_CFA_set_loc in libsetloc.so .debug_frame and sized 'z' augmentation in cfi-sized-aug.
    setloc_dso = args.bin / "libsetloc.so"
    setloc_frames = subprocess.check_output(["readelf", "-wf", setloc_dso], text=True)
    check("DW_CFA_set_loc:" in setloc_frames, f"{setloc_dso}: missing DW_CFA_set_loc in .debug_frame")
    check(
        subprocess.run([args.bin / "cfi-setloc-debugframe", "1"], capture_output=True).returncode == 0,
        "cfi-setloc-debugframe failed smoke run",
    )

    sized_aug = args.bin / "cfi-sized-aug"
    sized_frames = subprocess.check_output(["readelf", "-wf", sized_aug], text=True)
    check(
        re.search(r"Augmentation data:\s+1b 07 03\b", sized_frames) is not None,
        f"{sized_aug}: expected extra bytes in sized 'zR' CIE augmentation",
    )
    check(
        subprocess.run([sized_aug, "1"], capture_output=True).returncode == 0,
        "cfi-sized-aug failed smoke run",
    )

    # Verify CFI-less fallback-edge symbols have no FDE coverage and run cleanly.
    fallback = args.bin / "fallback-edge"
    fb_syms = subprocess.check_output(["readelf", "-Ws", fallback], text=True)
    fb_frames = frame_entries(fallback)
    for fn in ("nocfi_rt_sigreturn", "nocfi_proepi_frame", "nocfi_lazy_plt_stub"):
        m = re.search(rf"^\s*\d+:\s+([0-9a-f]+)\s+(\d+)\s+FUNC\s+\S+\s+\S+\s+\S+\s+{fn}$", fb_syms, re.M)
        check(m is not None, f"{fallback}: missing FUNC symbol {fn}")
        if m:
            lo = int(m[1], 16)
            hi = lo + int(m[2])
            check(
                not any(s < hi and lo < e for s, e, _ in fb_frames),
                f"{fallback}: unexpected CFI coverage for {fn}",
            )
    for sc in ("sa_restorer", "proepi", "lazy_plt", "vsyscall"):
        res = subprocess.run([fallback, "1", sc], capture_output=True, text=True)
        check(res.returncode == 0, f"{fallback} {sc}: {res.stderr.strip()}")

    # Verify promoted debug-bridge, post-exec, second-RX, align8-buildid, newline_dso, and cache-stress.
    for variant, expect_eh, expect_dbg in (
        ("eh", True, False),
        ("both", False, True),
        ("hole", False, False),
    ):
        b = args.bin / f"cfi-debug-bridge-{variant}"
        eh, _, dbg = subprocess.check_output(["objdump", "-WFN", b], text=True).partition(
            "Contents of the .debug_frame section:"
        )
        m = re.search(r"^\s*\d+:\s+([0-9a-f]+)\s+(\d+)\s+FUNC\s+\S+\s+\S+\s+\S+\s+bridge$",
                      subprocess.check_output(["readelf", "-Ws", b], text=True), re.M)
        check(m is not None, f"{b}: missing bridge symbol")
        if m:
            lo = int(m[1], 16)
            hi = lo + int(m[2])
            has_eh = any(int(a, 16) <= lo and hi <= int(z, 16)
                         for a, z in re.findall(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", eh))
            has_dbg = any(int(a, 16) <= lo and hi <= int(z, 16)
                          for a, z in re.findall(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", dbg))
            check(has_eh == expect_eh and has_dbg == expect_dbg,
                  f"{b}: bridge CFI eh={has_eh} dbg={has_dbg}, expected {expect_eh}/{expect_dbg}")
    side = args.bin / "cfi-debug-bridge-side"
    side_dbg = args.bin / "cfi-debug-bridge-side.debug"
    check(side_dbg.is_file(), "missing cfi-debug-bridge-side.debug")
    if side_dbg.is_file():
        link = subprocess.check_output(["readelf", "-wkN", side], text=True)
        check(side_dbg.name in link, f"{side}: missing .gnu_debuglink to {side_dbg.name}")
        side_frames = subprocess.check_output(["objdump", "-WFN", side_dbg], text=True)
        check("Contents of the .debug_frame section:" in side_frames,
              f"{side_dbg}: missing .debug_frame section")
    bridge_ids = {}
    for variant in ("eh", "both", "hole", "side"):
        p = args.bin / f"cfi-debug-bridge-{variant}"
        notes = subprocess.run(["readelf", "-n", p], capture_output=True, text=True, check=True).stdout
        m_bid = re.search(r"Build ID: ([0-9a-f]+)", notes)
        bridge_ids[variant] = m_bid[1] if m_bid else None
    check(
        None not in bridge_ids.values() and len(set(bridge_ids.values())) == 4,
        f"cfi-debug-bridge-*: expected 4 distinct build IDs, got {bridge_ids}",
    )
    both_bid = bridge_ids.get("both")
    if both_bid is not None:
        for variant, mask in (("hole", 0x01), ("side", 0x02)):
            want = both_bid[:-2] + f"{int(both_bid[-2:], 16) ^ mask:02x}"
            check(
                bridge_ids.get(variant) == want,
                f"cfi-debug-bridge-{variant}: expected build ID {want}, got {bridge_ids.get(variant)}",
            )
    if side_dbg.is_file():
        notes = subprocess.run(["readelf", "-n", side_dbg], capture_output=True, text=True, check=True).stdout
        m_bid = re.search(r"Build ID: ([0-9a-f]+)", notes)
        check(
            m_bid is not None and m_bid[1] == bridge_ids["side"],
            f"{side_dbg}: build ID {m_bid[1] if m_bid else None} != {bridge_ids['side']}",
        )
    omit_notes = subprocess.run(["readelf", "-n", omit], capture_output=True, text=True, check=True).stdout
    m_omit_bid = re.search(r"Build ID: ([0-9a-f]+)", omit_notes)
    check(
        m_omit_bid is not None and m_omit_bid[1] != bridge_ids["eh"],
        f"{omit}: expected build ID distinct from cfi-debug-bridge-eh, got {m_omit_bid[1] if m_omit_bid else None}",
    )

    for prefix in ("exec-replace", "exec-replace-nohdr"):
        res = subprocess.run(
            [args.bin / f"{prefix}-before", "1", (args.bin / f"{prefix}-after").resolve()],
            capture_output=True,
            text=True,
        )
        check(res.returncode == 0, f"{prefix}: {res.stderr.strip()}")
    nohdr_secs = subprocess.check_output(["readelf", "-WS", args.bin / "exec-replace-nohdr-after"], text=True)
    check(".eh_frame_hdr" not in nohdr_secs, "exec-replace-nohdr-after: unexpected .eh_frame_hdr")

    exec_self = args.bin / "exec-self"
    exec_self_hdrs = subprocess.check_output(["readelf", "-hWS", exec_self], text=True)
    check(
        re.search(r"Type:\s+DYN ", exec_self_hdrs) and ".eh_frame_hdr" in exec_self_hdrs,
        f"{exec_self}: expected ET_DYN PIE with .eh_frame_hdr",
    )
    check(
        re.search(r"\bcallq?\s+[0-9a-f]+ <exec_leaf>", disassemble(exec_self, "exec_caller")),
        f"{exec_self}: exec_caller must call exec_leaf",
    )
    for extra in ([], ["--direct"]):
        res = subprocess.run([exec_self, *extra, "1"], capture_output=True, text=True, check=False)
        parts = res.stdout.strip().split()
        check(
            res.returncode == 0
            and len(parts) == 5
            and parts[0].isdigit()
            and int(parts[1], 16) > 0x10000000
            and int(parts[2], 16) > int(parts[1], 16)
            and int(parts[3], 16) > 0
            and int(parts[4], 16) > 0,
            f"{exec_self} {extra}: unexpected output {res.stdout!r} (rc={res.returncode}, err={res.stderr.strip()})",
        )

    rx_phdrs = subprocess.check_output(["readelf", "-lW", args.bin / "second-rx-segment"], text=True)
    rx_loads = [line for line in rx_phdrs.splitlines() if "LOAD" in line and "R E" in line]
    check(len(rx_loads) >= 2, f"second-rx-segment: expected >=2 RX PT_LOAD segments, got {len(rx_loads)}")

    nc_dso = args.bin / "libnoncontig.so"
    nc_phdrs = subprocess.check_output(["readelf", "-lW", nc_dso], text=True)
    nc_rx_segs = []
    for line in nc_phdrs.splitlines():
        m = re.match(
            r"^\s*LOAD\s+0x([0-9a-f]+)\s+0x([0-9a-f]+)\s+0x[0-9a-f]+\s+0x[0-9a-f]+\s+0x([0-9a-f]+)\s+R E\b",
            line,
        )
        if m:
            off, va, memsz = (int(v, 16) for v in m.groups())
            nc_rx_segs.append((off, va, va + memsz))
    nc_syms = function_ranges(nc_dso)
    far_lo, far_hi = nc_syms["noncontig_far_leaf"]
    out_lo, out_hi = nc_syms["noncontig_outer"]
    check(
        len(nc_rx_segs) >= 2
        and any(va == 0x200000 and va != off and va <= far_lo and far_hi <= end for off, va, end in nc_rx_segs)
        and any(va != 0x200000 and va <= out_lo and out_hi <= end for off, va, end in nc_rx_segs),
        f"{nc_dso}: expected separate RX PT_LOAD at vaddr 0x200000 (vaddr != offset) covering noncontig_far_leaf, got {nc_rx_segs}",
    )
    nc_res = subprocess.run([args.bin / "noncontig-dso", "1"], capture_output=True, text=True)
    check(nc_res.returncode == 0, f"noncontig-dso: {nc_res.stderr.strip()}")

    # Verify dso-reuse loads libreuse-a.so and libreuse-b.so with distinct frame sizes at the same VA.
    ra_dso = args.bin / "libreuse-a.so"
    rb_dso = args.bin / "libreuse-b.so"
    ra_call = re.search(
        r"^\s*([0-9a-f]+):\s+callq?\s+[0-9a-f]+ <reuse_spin_a",
        disassemble(ra_dso, "reuse_entry_a"),
        re.M,
    )
    rb_call = re.search(
        r"^\s*([0-9a-f]+):\s+callq?\s+[0-9a-f]+ <reuse_spin_b",
        disassemble(rb_dso, "reuse_entry_b"),
        re.M,
    )
    ra_row = frame_row(ra_dso, int(ra_call[1], 16)) if ra_call else []
    rb_row = frame_row(rb_dso, int(rb_call[1], 16)) if rb_call else []
    ra_cfa = re.fullmatch(r"rsp\+(\d+)", ra_row[0]) if ra_row else None
    rb_cfa = re.fullmatch(r"rsp\+(\d+)", rb_row[0]) if rb_row else None
    check(
        ra_cfa is not None and rb_cfa is not None and int(rb_cfa[1]) - int(ra_cfa[1]) >= 128,
        f"dso-reuse: expected reuse_entry_b CFA ({rb_row}) to be >=128 bytes larger than reuse_entry_a ({ra_row})",
    )
    dr_bin = args.bin / "dso-reuse"
    dr_res = subprocess.run([dr_bin, "2"], capture_output=True, text=True)
    check(dr_res.returncode == 0, f"dso-reuse: {dr_res.stderr.strip()}")
    dr_interp = re.search(
        r"Requesting program interpreter: ([^\]]+)\]",
        subprocess.check_output(["readelf", "-l", dr_bin], text=True),
    )
    check(dr_interp is not None, f"{dr_bin}: missing PT_INTERP")
    if dr_interp is not None:
        ld_res = subprocess.run([dr_interp[1], str(dr_bin), "2"], capture_output=True, text=True)
        check(ld_res.returncode == 0, f"dso-reuse via loader: {ld_res.stderr.strip()}")

    sn_bin = args.bin / "sig-nested"
    sn_syms = function_ranges(sn_bin)
    for fn in ("sig_nested_spin", "sig_handler_b", "sig_handler_a", "sig_nested_outer", "ctx_spin", "ctx_entry",
               "jmp_spin", "run_siglongjmp", "jmp_trigger", "jmp_handler", "jmp_throw"):
        check(fn in sn_syms, f"{sn_bin}: missing {fn} symbol")
    for sc in ("sig_nested", "swapcontext", "siglongjmp", "siglongjmp_same"):
        sn_res = subprocess.run([sn_bin, "2", sc], capture_output=True, text=True)
        check(sn_res.returncode == 0, f"{sn_bin} {sc}: {sn_res.stderr.strip()}")
    # The standalone scenario cannot rely on sig_nested unblocking SIGUSR1.
    old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGUSR1})
    try:
        sn_res = subprocess.run([sn_bin, "2", "siglongjmp"], capture_output=True, text=True)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old_mask)
    check(sn_res.returncode == 0, f"{sn_bin} with SIGUSR1 blocked: {sn_res.stderr.strip()}")

    for align8 in (args.bin / "c-gcc-O2-align8-buildid", args.bin / "libwork-gcc-O2-align8-buildid.so"):
        align8_secs = subprocess.check_output(["readelf", "-WS", align8], text=True)
        m = re.search(
            r"\.note\.align8\.build-id\s+NOTE\s+\S+\s+\S+\s+\S+\s+\S+\s+\S+\s+\S+\s+\S+\s+(\d+)",
            align8_secs,
        )
        check(m is not None and int(m[1]) == 8, f"{align8}: expected 8-byte aligned .note.align8.build-id")
        notes = subprocess.run(["readelf", "-n", align8], capture_output=True, text=True, check=False)
        check(
            notes.returncode == 0 and "Warning:" not in notes.stderr and "Build ID:" in notes.stdout,
            f"{align8}: malformed 8-byte build-ID note: {notes.stderr.strip()}",
        )

    dynamic = args.bin / "dynamic-corner"
    check(unwind_pc(dynamic, "dl_cb") is not None, f"{dynamic}: dl_cb must call spin")
    dynamic_syms = function_ranges(dynamic)
    for fn in ("scenario_jit_fp", "scenario_jit_nofp"):
        check(fn in dynamic_syms, f"{dynamic}: missing {fn}")
    for mode in ("jit_fp", "jit_nofp"):
        res = subprocess.run([dynamic, "1", mode], capture_output=True, text=True)
        check(res.returncode == 0, f"{dynamic} {mode}: {res.stderr.strip()}")
    extra_arg = subprocess.run([dynamic, "1", "jit_fp", "/tmp"], capture_output=True, text=True)
    check(extra_arg.returncode == 2, f"{dynamic} jit_fp /tmp: expected exit 2, got {extra_arg.returncode}")
    for mode, name in (("plain_dso", "libplugin.so"), ("newline_dso", "lib plugin\nname.so")):
        with tempfile.TemporaryDirectory() as directory:
            res = subprocess.run([dynamic, "2", mode, directory], capture_output=True, text=True)
            check(res.returncode == 0, f"{dynamic} {mode}: {res.stderr.strip()}")
            plugin = Path(directory) / name
            check(plugin.is_file() and plugin.read_bytes() == (args.bin / "libplugin-a.so").read_bytes(),
                  f"{dynamic} {mode}: missing or incorrect replay file {name!r}")

    stress = args.bin / "cache-stress"
    stress_syms = subprocess.check_output(["readelf", "-Ws", stress], text=True)
    stress_fns = re.findall(r"\bstress_fn_\d{4}\b", stress_syms)
    check(len(stress_fns) >= 300, f"{stress}: expected >=300 stress_fn_* symbols, got {len(stress_fns)}")
    check(subprocess.run([stress, "1"], capture_output=True).returncode == 0, "cache-stress failed smoke run")

    # libgcc-unwind: callbacks from libgcc_s's _Unwind_Backtrace and from the
    # phase 1 search in _Unwind_RaiseException through a "zPR" personality.
    lgu = args.bin / "libgcc-unwind"
    lgu_dyn = subprocess.check_output(["readelf", "-dW", "--dyn-syms", lgu], text=True)
    check("Shared library: [libgcc_s.so.1]" in lgu_dyn, f"{lgu}: expected libgcc_s.so.1 in DT_NEEDED")
    for sym in ("_Unwind_Backtrace", "_Unwind_RaiseException"):
        check(
            re.search(rf"\bUND {sym}@", lgu_dyn),
            f"{lgu}: {sym} must be imported from libgcc_s.so.1",
        )
    lgu_syms = function_ranges(lgu)
    lgu_frames = subprocess.check_output(["readelf", "-wfN", lgu], text=True)
    pers_lo, pers_hi = lgu_syms["personality_frame"]
    pers_cie = None
    for cie, lo, hi in re.findall(r" FDE cie=([0-9a-f]+) pc=([0-9a-f]+)\.\.([0-9a-f]+)", lgu_frames):
        if int(lo, 16) == pers_lo and int(hi, 16) == pers_hi:
            pers_cie = re.search(rf"^{cie} [0-9a-f]+ [0-9a-f]+ CIE\n(.*?)\n\n", lgu_frames, re.M | re.S)
    check(
        pers_cie
        and 'Augmentation:          "zPR"' in pers_cie[1]
        and re.search(r"Augmentation data:\s+9b ", pers_cie[1]),
        f"{lgu}: personality_frame needs a zPR CIE with an indirect pcrel personality (0x9b)",
    )
    for caller, callee in (
        ("bt_callback", "spin"),
        ("search_personality", "spin"),
        ("raise_outer", "personality_frame"),
        ("personality_frame", "raise_inner"),
    ):
        check(
            re.search(rf"\bcallq?\s+[0-9a-f]+ <{callee}>", disassemble(lgu, caller)),
            f"{lgu}: {caller} must call {callee}",
        )
    for sc in ("unwind_backtrace", "unwind_search"):
        res = subprocess.run([lgu, "1", sc], capture_output=True, text=True)
        check(res.returncode == 0, f"{lgu} {sc}: {res.stderr.strip()}")

    # ifunc-lazy: an IFUNC in libifunc-impl.so bound lazily through the PLT of
    # libifunc-user.so, which must not request immediate binding.
    impl, user = args.bin / "libifunc-impl.so", args.bin / "libifunc-user.so"
    check(
        re.search(r"\bIFUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+ifunc_target$",
                  subprocess.check_output(["readelf", "-sW", "--dyn-syms", impl], text=True), re.M),
        f"{impl}: ifunc_target must be an exported STT_GNU_IFUNC symbol",
    )
    user_relocs = subprocess.check_output(["readelf", "-rW", user], text=True)
    user_dyn = subprocess.check_output(["readelf", "-dW", user], text=True)
    check(
        re.search(r"R_X86_64_JUMP_SLOT\s+0+\s+ifunc_target \+ 0", user_relocs)
        and "BIND_NOW" not in user_dyn
        and not re.search(r"\(FLAGS_1\).*\bNOW\b", user_dyn),
        f"{user}: expected a lazily bound PLT slot for ifunc_target",
    )
    env = {k: v for k, v in os.environ.items() if k != "LD_BIND_NOW"}
    for sc in ("ifunc_lazy", "ifunc_eager"):
        res = subprocess.run([args.bin / "ifunc-lazy", "2", sc], capture_output=True, text=True, env=env)
        check(res.returncode == 0, f"ifunc-lazy {sc}: {res.stderr.strip()}")

    # Position-independent program and shared library linked at non-zero bases.
    for binary, base in (
        (args.bin / "c-gcc-O2-base-exe", 0x10000000),
        (args.bin / "libwork-gcc-O2-base.so", 0x20000000),
    ):
        headers = subprocess.check_output(["readelf", "-hlW", binary], text=True)
        loads = re.findall(r"^\s+LOAD\s+0x[0-9a-f]+ 0x([0-9a-f]+)", headers, re.M)
        check(
            re.search(r"Type:\s+DYN ", headers) and loads and int(loads[0], 16) == base,
            f"{binary}: expected ET_DYN with the first PT_LOAD at {base:#x}",
        )
    for name, lib in (("c-gcc-O2-base-exe", "libwork-gcc-O2-lld.so"), ("c-gcc-O2-base-dso", "libwork-gcc-O2-base.so")):
        check(
            f"Shared library: [{lib}]" in subprocess.check_output(["readelf", "-dW", args.bin / name], text=True),
            f"{name}: expected {lib} in DT_NEEDED",
        )
        res = subprocess.run([args.bin / name, "1", "c_shlib"], capture_output=True, text=True)
        check(res.returncode == 0, f"{name} c_shlib: {res.stderr.strip()}")

    c_bin = args.bin / "c-gcc-O2"
    check("scenario_pthreads" in function_ranges(c_bin), f"{c_bin}: missing scenario_pthreads")
    res = subprocess.run([c_bin, "1", "c_pthreads"], capture_output=True, text=True)
    check(res.returncode == 0, f"{c_bin} c_pthreads: {res.stderr.strip()}")

    # Mixed GCC/Clang split DWARF: GCC emits .debug_line.dwo while Clang uses its
    # skeleton file table. dwp-mixed must resolve strictly from dwp-mixed.dwp.
    from check_dwp import verify_dwp_artifacts

    dwp_bin = args.bin / "dwp-mixed"
    dwp_pkg = args.bin / "dwp-mixed.dwp"
    dwp_loose = args.bin / "dwp-mixed-loose"
    llvm_dwarfdump = os.environ.get("LLVM_DWARFDUMP", "llvm-dwarfdump")
    llvm_symbolizer = os.environ.get("LLVM_SYMBOLIZER", "llvm-symbolizer")
    try:
        verify_dwp_artifacts(dwp_bin, dwp_loose)
    except (OSError, ValueError, subprocess.CalledProcessError) as err:
        errors.append(str(err))
    if dwp_pkg.is_file():
        dwp_secs = subprocess.check_output(["readelf", "-WS", dwp_pkg], text=True)
        check(
            ".debug_cu_index" in dwp_secs and ".debug_line.dwo" in dwp_secs,
            f"{dwp_pkg}: expected .debug_cu_index and .debug_line.dwo",
        )
        cu_index = subprocess.check_output([llvm_dwarfdump, "--debug-cu-index", dwp_pkg], text=True)
        line_ranges = re.findall(
            r"^\s*\d+\s+0x[0-9a-f]+\s+\[0x[0-9a-f]+,\s*0x[0-9a-f]+\)\s+\[0x[0-9a-f]+,\s*0x[0-9a-f]+\)\s+"
            r"(\[0x[0-9a-f]+,\s*0x[0-9a-f]+\))",
            cu_index,
            re.M,
        )
        check(
            len(line_ranges) == 2
            and line_ranges.count("[0x00000000, 0x00000000)") == 1,
            f"{dwp_pkg}: expected 2 units with exactly one empty LINE contribution, got {line_ranges}",
        )
    sym_stacks = {}
    leaf_stacks = {}
    for binary in (dwp_bin, dwp_loose):
        call_match = re.search(
            r"^\s*([0-9a-f]+):\s+callq?\s+[0-9a-f]+ <dwp_leaf>$",
            disassemble(binary, "dwp_clang_caller"),
            re.M,
        )
        check(call_match is not None, f"{binary}: dwp_clang_caller must call dwp_leaf")
        if call_match:
            sym_env = dict(os.environ, LC_ALL="C", DEBUGINFOD_URLS="")
            out = subprocess.check_output(
                [llvm_symbolizer, "--no-debuginfod", "-e", binary, "-i", f"0x{call_match[1]}"],
                env=sym_env, text=True,
            ).strip().splitlines()
            frames = []
            for i in range(0, len(out) - 1, 2):
                m_loc = re.match(r"^([^:]+):([1-9]\d*)", out[i + 1])
                frames.append((out[i], Path(m_loc[1]).name if m_loc else out[i + 1], m_loc[2] if m_loc else "0"))
            sym_stacks[binary] = frames
        leaf_addrs = re.findall(r"^\s*([0-9a-f]+):\s+", disassemble(binary, "dwp_leaf"), re.M)
        check(bool(leaf_addrs), f"{binary}: missing dwp_leaf instructions")
        if leaf_addrs:
            sym_env = dict(os.environ, LC_ALL="C", DEBUGINFOD_URLS="")
            out = [
                line for line in subprocess.check_output(
                    [llvm_symbolizer, "--no-debuginfod", "-e", binary, *[f"0x{a}" for a in leaf_addrs]],
                    env=sym_env, text=True,
                ).splitlines()
                if line.strip()
            ]
            lframes = []
            for i in range(0, len(out) - 1, 2):
                m_loc = re.match(r"^([^:]+):([1-9]\d*)", out[i + 1])
                lframes.append((out[i], Path(m_loc[1]).name if m_loc else out[i + 1], m_loc[2] if m_loc else "0"))
            check(
                len(lframes) == len(leaf_addrs)
                and all(sym == "dwp_leaf" and fname == "gcc_unit.c" and 11 <= int(line) <= 18 for sym, fname, line in lframes),
                f"{binary}: unexpected dwp_leaf symbolization {lframes}",
            )
            leaf_stacks[binary] = lframes
    want_frames = [
        ("dwp_inline_inner", "clang_inline.h", "15"),
        ("dwp_inline_outer", "clang_inline.h", "21"),
        ("dwp_clang_caller", "clang_unit.c", "23"),
    ]
    for binary, frames in sym_stacks.items():
        check(
            frames == want_frames,
            f"{binary}: unexpected inline symbolization {frames}",
        )
    if len(sym_stacks) == 2:
        check(
            sym_stacks[dwp_bin] == sym_stacks[dwp_loose],
            f"{dwp_bin}: symbolization mismatch vs loose control: {sym_stacks[dwp_bin]} vs {sym_stacks[dwp_loose]}",
        )
    if len(leaf_stacks) == 2:
        check(
            leaf_stacks[dwp_bin] == leaf_stacks[dwp_loose],
            f"{dwp_bin}: dwp_leaf symbolization mismatch vs loose control: "
            f"{leaf_stacks[dwp_bin]} vs {leaf_stacks[dwp_loose]}",
        )
    for binary in (dwp_bin, dwp_loose):
        res = subprocess.run([binary, "1"], capture_output=True, text=True)
        check(res.returncode == 0, f"{binary} 1: {res.stderr.strip()}")
        bad = subprocess.run([binary, "0"], capture_output=True, text=True)
        check(bad.returncode == 2, f"{binary} 0: expected exit 2, got {bad.returncode}")

    # Post-clone parent/child unwinding at the same PC (cfi_clone_shared).
    clone_bin = args.bin / "clone-after"
    clone_hdrs = subprocess.check_output(["readelf", "-hWS", clone_bin], text=True)
    check(
        re.search(r"Type:\s+EXEC ", clone_hdrs) and ".eh_frame_hdr" in clone_hdrs,
        f"{clone_bin}: expected ET_EXEC with .eh_frame_hdr",
    )
    clone_syms = function_ranges(clone_bin)
    clone_frames = subprocess.check_output(["readelf", "-wfN", clone_bin], text=True)
    clone_fde = fde_block(clone_frames, *clone_syms["cfi_clone_after"])
    want_expr = (
        "DW_CFA_val_expression: r16 (rip) "
        "(DW_OP_breg0 (rax): 0; DW_OP_bra: 4; DW_OP_lit0; "
        "DW_OP_skip: 3; DW_OP_breg7 (rsp): 0; DW_OP_deref)"
    )
    for token in (
        want_expr,
        "DW_CFA_undefined: r16 (rip)",
        "DW_CFA_remember_state",
        "DW_CFA_restore_state",
    ):
        check(token in clone_fde, f"{clone_bin}: cfi_clone_after FDE missing {token}")
    shared_m = re.search(
        r"^\s*\d+:\s+([0-9a-f]+)\s+\d+\s+\S+\s+\S+\s+\S+\s+\S+\s+cfi_clone_shared$",
        subprocess.check_output(["readelf", "-Ws", clone_bin], text=True),
        re.M,
    )
    check(shared_m is not None, f"{clone_bin}: missing cfi_clone_shared symbol")
    if shared_m:
        shared_pc = int(shared_m[1], 16)
        check(
            re.search(
                rf"DW_CFA_advance_loc\d*:\s+\d+\s+to\s+0*{shared_pc:x}\n"
                rf"\s+DW_CFA_remember_state\n\s+{re.escape(want_expr)}",
                clone_fde,
            ) is not None,
            f"{clone_bin}: cfi_clone_shared missing exact val_expression transition",
        )
        clone_code = disassemble(clone_bin, "cfi_clone_after")
        check(
            re.search(
                rf"^\s*{shared_pc - 2:x}:\s+syscall\s*$\n\n^0*{shared_pc:x} <cfi_clone_shared>:",
                clone_code,
                re.M,
            ) is not None,
            f"{clone_bin}: cfi_clone_shared must immediately follow syscall",
        )
        before_cols = frame_columns(clone_bin, shared_pc - 2)
        shared_cols = frame_columns(clone_bin, shared_pc)
        child_cols = frame_columns(clone_bin, shared_pc + 4)
        check(
            before_cols.get("CFA") == "rsp+8" and before_cols.get("ra") == "c-8",
            f"{clone_bin}: before cfi_clone_shared expected rsp+8/c-8, got {before_cols}",
        )
        check(
            shared_cols.get("CFA") == "rsp+8" and shared_cols.get("ra") == "vexp",
            f"{clone_bin}: cfi_clone_shared expected rsp+8/vexp, got {shared_cols}",
        )
        check(
            child_cols.get("ra") == "u",
            f"{clone_bin}: child path expected undefined ra, got {child_cols}",
        )
    clone_res = subprocess.run([clone_bin, "2"], capture_output=True, text=True)
    clone_lines = [line.split() for line in clone_res.stdout.splitlines() if line.strip()]
    check(
        clone_res.returncode == 0
        and len(clone_lines) == 4
        and clone_lines[0][0] == "parent"
        and clone_lines[1][0] == "shared"
        and clone_lines[2][0] == "child"
        and clone_lines[3][0] == "child"
        and len({clone_lines[0][1], clone_lines[2][1], clone_lines[3][1]}) == 3,
        f"{clone_bin} 2: unexpected output {clone_res.stdout!r} (rc={clone_res.returncode})",
    )

    # jitmove extended jitdump headers (0, 8 and 4096 extra header bytes).
    jitmove_bin = (args.bin / "jitmove").resolve()
    for bad_extra in ("-1", "nope"):
        bad_res = subprocess.run(
            [jitmove_bin, "--reuse", "--header-extra", bad_extra, "1"],
            capture_output=True, text=True,
        )
        check(
            bad_res.returncode != 0,
            f"{jitmove_bin} --header-extra {bad_extra}: expected nonzero exit",
        )
    with tempfile.TemporaryDirectory(prefix="jitmove-check.") as tmp:
        for extra in (0, 8, 4096):
            sub = Path(tmp) / f"extra-{extra}"
            sub.mkdir()
            res = subprocess.run(
                [jitmove_bin, "--reuse", "--header-extra", str(extra), "1"],
                cwd=sub, capture_output=True, text=True,
            )
            check(
                res.returncode == 0,
                f"{jitmove_bin} --reuse --header-extra {extra}: {res.stderr.strip()}",
            )
            dumps = list(sub.glob("jit-*.dump"))
            check(len(dumps) == 1, f"jitmove extra={extra}: expected 1 jitdump, got {dumps}")
            if len(dumps) == 1:
                raw = dumps[0].read_bytes()
                magic = int.from_bytes(raw[0:4], "little")
                version = int.from_bytes(raw[4:8], "little")
                total_size = int.from_bytes(raw[8:12], "little")
                check(
                    magic == 0x4A695444
                    and version == 1
                    and total_size == 40 + extra
                    and raw[40 : 40 + extra] == b"\x5a" * extra,
                    f"jitmove extra={extra}: bad header magic={magic:#x} ver={version} size={total_size}",
                )
                pos = total_size
                types = []
                while pos + 16 <= len(raw):
                    rtype = int.from_bytes(raw[pos : pos + 4], "little")
                    rsize = int.from_bytes(raw[pos + 4 : pos + 8], "little")
                    if rsize < 16 or pos + rsize > len(raw):
                        types.append(f"bad:{rsize}")
                        break
                    types.append(rtype)
                    pos += rsize
                check(
                    types == [2, 4, 0, 2, 0, 3] and pos == len(raw),
                    f"jitmove extra={extra}: unexpected records {types} (pos={pos}, len={len(raw)})",
                )

    # cfi-pcrel-sleb: parse .eh_frame directly (GNU readelf fails on sleb128 FDEs).
    from patch_pcrel_sleb import (
        DW_EH_PE_PCREL_SDATA4,
        DW_EH_PE_PCREL_SLEB128,
        cie_fde_enc_offset,
        decode_leb128,
        find_eh_frame,
        parse_eh_entries,
    )

    sleb_bin = args.bin / "cfi-pcrel-sleb"
    sleb_syms = function_ranges(sleb_bin)
    sleb_eh_va, sleb_eh_off, sleb_eh_sz = find_eh_frame(sleb_bin)
    sleb_eh = sleb_bin.read_bytes()[sleb_eh_off : sleb_eh_off + sleb_eh_sz]
    sleb_cies, sleb_fdes = parse_eh_entries(sleb_eh)
    cie_refs = {}
    for _, cie_pos, _, _ in sleb_fdes:
        cie_refs[cie_pos] = cie_refs.get(cie_pos, 0) + 1
    found_fdes = {}
    for _, cie_pos, loc_off, end in sleb_fdes:
        if cie_pos not in sleb_cies:
            continue
        enc_off = cie_fde_enc_offset(sleb_eh, cie_pos)
        if enc_off is None:
            continue
        enc = sleb_eh[enc_off]
        if enc == DW_EH_PE_PCREL_SLEB128:
            delta, pos = decode_leb128(sleb_eh, loc_off, signed=True)
            rng, pos = decode_leb128(sleb_eh, pos, signed=True)
            start = sleb_eh_va + loc_off + delta
            cfa_bytes = sleb_eh[pos:end]
            found_fdes[(enc, start, start + rng)] = (delta, cie_refs[cie_pos], cfa_bytes)
        elif enc == DW_EH_PE_PCREL_SDATA4 and loc_off + 8 <= end:
            delta = int.from_bytes(sleb_eh[loc_off : loc_off + 4], "little", signed=True)
            rng = int.from_bytes(sleb_eh[loc_off + 4 : loc_off + 8], "little")
            start = sleb_eh_va + loc_off + delta
            cfa_bytes = sleb_eh[loc_off + 8 : end]
            found_fdes[(enc, start, start + rng)] = (delta, cie_refs[cie_pos], cfa_bytes)
    for fn, enc in (
        ("pcrel_sleb_frame", DW_EH_PE_PCREL_SLEB128),
        ("pcrel_sdata4_frame", DW_EH_PE_PCREL_SDATA4),
    ):
        lo, hi = sleb_syms[fn]
        info = found_fdes.get((enc, lo, hi))
        check(
            info is not None and info[0] < 0 and info[1] == 1 and b"\x0e\x30" in info[2],
            f"{sleb_bin}: {fn} expected dedicated enc={enc:#x} FDE with negative delta and CFA +48, got {info}",
        )
    sleb_notes = subprocess.check_output(["readelf", "-n", sleb_bin], text=True)
    check(
        re.search(r"Build ID:\s+([0-9a-f]+)", sleb_notes) is not None,
        f"{sleb_bin}: missing GNU build ID",
    )
    sleb_dump = subprocess.run(
        [os.environ.get("LLVM_DWARFDUMP", "llvm-dwarfdump"), "--eh-frame", sleb_bin],
        capture_output=True, text=True,
    )
    check(
        sleb_dump.returncode == 0 and not sleb_dump.stderr.strip(),
        f"{sleb_bin}: llvm-dwarfdump --eh-frame failed (rc={sleb_dump.returncode}, err={sleb_dump.stderr.strip()})",
    )
    check(
        re.search(r"Augmentation data:\s+19\b", sleb_dump.stdout) is not None,
        f"{sleb_bin}: llvm-dwarfdump missing Augmentation data: 19",
    )

    sleb_llvm = llvm_frame_rows(sleb_dump.stdout)
    for fn in ("pcrel_sleb_frame", "pcrel_sdata4_frame"):
        lo, hi = sleb_syms[fn]
        check(
            re.search(rf"pc=0*{lo:x}\.\.\.0*{hi:x}\b", sleb_dump.stdout) is not None,
            f"{sleb_bin}: llvm-dwarfdump missing pc={lo:#x}...{hi:#x} for {fn}",
        )
        rows = next(
            (r for r in sleb_llvm.values() if r and min(r) == lo and all(lo <= addr < hi for addr in r)),
            {},
        )
        check(
            bool(rows),
            f"{sleb_bin}: llvm_frame_rows missing rows for {fn} ({lo:#x}..{hi:#x})",
        )
        fn_code = disassemble(sleb_bin, fn)
        norm_insns = [
            re.sub(r"^callq?\s+[0-9a-f]+\s+<spin>$", "call <spin>", " ".join(m[1].split()))
            for m in re.finditer(r"^\s*[0-9a-f]+:\s+(.+?)\s*$", fn_code, re.M)
        ]
        check(
            norm_insns == ["sub $0x28,%rsp", "call <spin>", "add $0x28,%rsp", "ret"],
            f"{sleb_bin}: unexpected {fn} instructions {norm_insns}",
        )
        call_m = re.search(r"^\s*([0-9a-f]+):\s+callq?\s+[0-9a-f]+\s+<spin>$", fn_code, re.M)
        ret_m = re.search(r"^\s*([0-9a-f]+):\s+ret$", fn_code, re.M)
        call_pc = int(call_m[1], 16) if call_m else None
        ret_pc = int(ret_m[1], 16) if ret_m else None
        u_pc = unwind_pc(sleb_bin, fn)
        for label, pc, want_cfa in (
            ("entry", lo, "r7+8"),
            ("call spin", call_pc, "r7+48"),
            ("unwind_pc", u_pc, "r7+48"),
            ("ret", ret_pc, "r7+8"),
        ):
            active = rows[max(a for a in rows if a <= pc)] if rows and pc is not None else {}
            check(
                active.get("CFA") == want_cfa and active.get(16) == "c-8",
                f"{sleb_bin}: {fn} at {label} ({pc:#x}) expected CFA={want_cfa}/r16=c-8, got {active!r}",
            )
    for sc in ("pcrel_sleb", "pcrel_sdata4"):
        res = subprocess.run([sleb_bin, "1", sc], capture_output=True, text=True)
        check(res.returncode == 0, f"{sleb_bin} {sc}: {res.stderr.strip()}")

    if errors:
        sys.exit("\n".join(errors))
    print("Workload call, stack, CFI, and loader checks passed.")


if __name__ == "__main__":
    os.environ["DEBUGINFOD_URLS"] = ""
    main()
