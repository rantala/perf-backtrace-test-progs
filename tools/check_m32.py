# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check i386 debug-frame fixtures without perf or a 32-bit runtime."""

import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

from check_cases import function_ranges
from check_cross import check_elf_header, covered, frame_dump


def output(*args):
    return subprocess.check_output(
        args, text=True, env={**os.environ, "LC_ALL": "C"}
    )


def frame_ranges(text):
    return [
        (int(lo, 16), int(hi, 16))
        for lo, hi in re.findall(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", text)
    ]


def check(binary, variant, names):
    headers = output("readelf", "-hWS", binary)
    if "ELF32" not in headers or "Intel 80386" not in headers:
        sys.exit(f"{binary}: expected an i386 ELF")
    # Disable automatic debuglink following to distinguish embedded CFI.
    eh, _, debug = output("objdump", "-WFN", binary).partition("Contents of the .debug_frame section:")
    if variant == "-split":
        sidecar = Path(f"{binary}.debug")
        link = output("readelf", "-wkN", binary)
        if debug or sidecar.name not in link or not sidecar.is_file():
            sys.exit(f"{binary}: expected debug CFI only in {sidecar}")
        crc = re.search(r"CRC value: (0x[0-9a-f]+)", link)
        if not crc or int(crc[1], 16) != zlib.crc32(sidecar.read_bytes()):
            sys.exit(f"{binary}: debuglink CRC does not match {sidecar}")
        debug = output("objdump", "-WFN", sidecar).partition("Contents of the .debug_frame section:")[2]

    compressed = re.search(r"\.debug_frame\s+PROGBITS .*\sC\s", headers)
    if bool(compressed) != (variant == "-gz"):
        sys.exit(f"{binary}: unexpected .debug_frame compression")

    eh_ranges = frame_ranges(eh)
    debug_ranges = frame_ranges(debug)
    symbols = function_ranges(binary)
    for name in names:
        start, end = symbols[name]
        if any(lo < end and start < hi for lo, hi in eh_ranges):
            sys.exit(f"{binary}: unexpected .eh_frame coverage for {name}")
        if not any(lo <= start and end <= hi for lo, hi in debug_ranges):
            sys.exit(f"{binary}: missing .debug_frame coverage for {name}")


def check_corner(binary, symbol):
    check_elf_header(binary, "m32")
    if not covered(frame_ranges(frame_dump(binary)), *function_ranges(binary)[symbol]):
        sys.exit(f"{binary}: missing CFI on {symbol}")
    if symbol == "scenario_dlopen" and "[$ORIGIN/m32]" not in output("readelf", "-d", binary):
        sys.exit(f"{binary}: expected i386 plugin path $ORIGIN/m32")


def leb128(data, pos, signed=False):
    value = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            break
    if signed and byte & 0x40:
        value -= 1 << shift
    return value, pos


# Initial instructions of both CIEs: DW_CFA_def_cfa %esp+4, %eip at cfa-4.
DATAREL_CIE_INSNS = bytes((0x0C, 4, 4, 0x88, 1))
# CFA offset (from %esp) required in each function: 4 at the stack
# allocation, 32 from the next instruction, at the return address of the
# call to spin minus one and at the release, and 4 again at the ret.
DATAREL_CFA_AT = (("sub", 4), ("after sub", 32), ("call", 32), ("add", 32), ("ret", 4))


# DW_CFA_advance_loc1, DW_CFA_advance_loc2 and DW_CFA_advance_loc4 operand sizes.
ADVANCE_LOC_SIZES = {0x02: 1, 0x03: 2, 0x04: 4}


def cfa_rows(insns, code_align):
    """Return (location offset, CFA offset) rows from FDE instructions.

    Only the DW_CFA_advance_loc forms, DW_CFA_def_cfa_offset and DW_CFA_nop
    are expected. Any other opcode adds a marker row so the check fails.
    """
    rows, loc, pos = [], 0, 0
    while pos < len(insns):
        op = insns[pos]
        if op & 0xC0 == 0x40:  # DW_CFA_advance_loc
            loc += (op & 0x3F) * code_align
            pos += 1
        elif op in ADVANCE_LOC_SIZES:  # DW_CFA_advance_loc1, 2, 4
            size = ADVANCE_LOC_SIZES[op]
            loc += int.from_bytes(insns[pos + 1 : pos + 1 + size], "little") * code_align
            pos += 1 + size
        elif op == 0:  # DW_CFA_nop
            pos += 1
        elif op == 0x0E:  # DW_CFA_def_cfa_offset
            value, pos = leb128(insns, pos + 1)
            rows.append((loc, value))
        else:
            rows.append((loc, f"opcode {op:#x}"))
            break
    return rows


def instruction_addresses(binary, name):
    """Return the addresses DATAREL_CFA_AT names in an i386 frame function.

    "call" is the return address of the call to spin minus one, the PC an
    unwinder looks up for this frame while spin runs.
    """
    dis = output("objdump", "-d", "--no-show-raw-insn", f"--disassemble={name}", str(binary))
    insns = [(int(a, 16), text) for a, text in re.findall(r"^\s*([0-9a-f]+):\s+(.+?)\s*$", dis, re.M)]
    kinds = [
        "sub" if re.fullmatch(r"sub\s+\$0x1c,%esp", text)
        else "call" if re.fullmatch(r"call\s+[0-9a-f]+ <spin>", text)
        else "add" if re.fullmatch(r"add\s+\$0x1c,%esp", text)
        else "ret" if text == "ret"
        else None
        for _, text in insns
    ]
    if [k for k in kinds if k] != ["sub", "call", "add", "ret"] or kinds[-1] != "ret":
        sys.exit(f"{binary}: expected sub, call spin, add and ret in {name}")
    sub, call = kinds.index("sub"), kinds.index("call")
    return {
        "sub": insns[sub][0],
        "after sub": insns[sub + 1][0],
        "call": insns[call + 1][0] - 1,
        "add": insns[kinds.index("add")][0],
        "ret": insns[kinds.index("ret")][0],
    }


def check_datarel(binary):
    """Decode the datarel and pcrel FDEs of datarel-m32 by hand.

    The datarel initial_location is relative to DT_PLTGOT (the GOT), the data
    base libgcc uses for i386 .eh_frame. GNU readelf does not apply it.
    """
    check_elf_header(binary, "m32")
    sections = output("readelf", "-WS", binary)
    eh = re.search(r"\]\s+\.eh_frame\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)", sections)
    got = re.search(r"\(PLTGOT\)\s+(0x[0-9a-f]+)", output("readelf", "-dW", binary))
    if not eh or not got:
        sys.exit(f"{binary}: missing .eh_frame or DT_PLTGOT")
    eh_va, eh_off, eh_size = (int(v, 16) for v in eh.groups())
    data = binary.read_bytes()[eh_off : eh_off + eh_size]
    bases = {0x1B: None, 0x3B: int(got[1], 16)}  # pcrel, datarel (sdata4)
    cies, fdes, pos = {}, {}, 0
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos : pos + 4], "little")
        if length == 0:
            break
        body, end = pos + 4, pos + 4 + length
        cie_id = int.from_bytes(data[body : body + 4], "little")
        if cie_id == 0:
            # Only version 1 "zR" CIEs, whose augmentation data is the
            # FDE pointer encoding.
            aug_end = data.index(b"\x00", body + 5)
            if data[body + 4] == 1 and data[body + 5 : aug_end] == b"zR":
                code, at = leb128(data, aug_end + 1)
                align, at = leb128(data, at, signed=True)
                ra = data[at]
                aug_len, at = leb128(data, at + 1)
                enc = data[at]
                insns = data[at + aug_len : end].rstrip(b"\x00")
                cies[pos] = (enc, (code, align, ra, insns))
        else:
            enc, fields = cies.get(body - cie_id, (None, None))
            if enc in bases:
                loc = body + 4
                value = int.from_bytes(data[loc : loc + 4], "little", signed=True)
                start = (bases[enc] if bases[enc] is not None else eh_va + loc) + value
                size = int.from_bytes(data[loc + 4 : loc + 8], "little")
                aug_len, at = leb128(data, loc + 8)
                fdes[(enc, start, start + size)] = (fields, cfa_rows(data[at + aug_len : end], fields[0]))
        pos = end
    symbols = function_ranges(binary)
    fields = (1, -4, 8, DATAREL_CIE_INSNS)
    for enc, name in ((0x3B, "datarel_frame"), (0x1B, "pcrel_frame")):
        start, end = symbols[name]
        fde = fdes.get((enc, start, end))
        if not fde or fde[0] != fields:
            sys.exit(f"{binary}: no FDE with encoding {enc:#x} and CIE fields {fields} covering {name}")
        # The CIE's DW_CFA_def_cfa %esp, 4 applies until the first row.
        rows = [(0, 4), *fde[1]]
        addresses = instruction_addresses(binary, name)
        if addresses["sub"] != start:
            sys.exit(f"{binary}: {name} does not start with its stack allocation")
        for where, want in DATAREL_CFA_AT:
            got = next(off for loc, off in reversed(rows) if start + loc <= addresses[where])
            if got != want:
                sys.exit(f"{binary}: {name} CFA at {where} is esp+{got}, expected esp+{want}")

def main():
    directory = Path(sys.argv[1])
    for variant in ("", "-split", "-gz"):
        stem = f"gcc-O2-debugframe{variant}-m32"
        check(directory / f"c-{stem}", variant, ("spin", "shlib_cb", "scenario_shlib", "main"))
        check(directory / f"libwork-{stem}.so", variant, ("lib_inner", "lib_outer"))
    for compiler in ("gcc-O2", "clang-O2", "gcc-O2-fp"):
        check_corner(directory / f"corner-{compiler}-m32", "scenario_dlopen")
    for plugin in ("a", "b"):
        check_corner(directory / "m32" / f"libplugin-{plugin}.so", "plugin_run")
    check_datarel(directory / "datarel-m32")
    print("i386 debug-frame, corner plugin and datarel checks passed.")


if __name__ == "__main__":
    main()
