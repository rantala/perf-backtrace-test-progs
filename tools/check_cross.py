#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check cross-compiled C workloads and architecture-specific edge fixtures."""

import argparse
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

C_ENV = {**os.environ, "LC_ALL": "C"}

ARCH_ELF = {
    "aarch64": ("ELF64", "AArch64", "2's complement, little endian"),
    "riscv64": ("ELF64", "RISC-V", "2's complement, little endian"),
    "armhf": ("ELF32", "ARM", "2's complement, little endian"),
    "s390x": ("ELF64", "IBM S/390", "2's complement, big endian"),
    "loongarch64": ("ELF64", "LoongArch", "2's complement, little endian"),
    "ppc64le": ("ELF64", "PowerPC64", "2's complement, little endian"),
    "m32": ("ELF32", "Intel 80386", "2's complement, little endian"),
}


def output(*args):
    return subprocess.check_output(args, env=C_ENV, text=True)


def frame_dump(binary, *, sidecar=False):
    result = subprocess.run(
        ["readelf", "-wfN", binary],
        env=C_ENV,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        # readelf exits 1 on --only-keep-debug sidecars because PT_INTERP is NOBITS,
        # while still emitting the complete .debug_frame section to stdout.
        benign = all(
            not line.strip()
            or "Unable to find program interpreter name" in line
            or "has the NOBITS type" in line
            for line in result.stderr.splitlines()
        )
        if not (sidecar and benign and result.stdout):
            sys.exit(f"readelf -wfN {binary} failed ({result.returncode}): {result.stderr}")
    return result.stdout


def function_ranges(binary):
    # Thumb function symbols have bit 0 set, the FDE ranges do not.
    thumb_bit = 1 if re.search(r"Machine:\s+ARM$", output("readelf", "-h", binary), re.M) else 0
    ranges = {}
    for line in output("readelf", "-Ws", binary).splitlines():
        fields = line.split()
        if len(fields) >= 8 and fields[3] == "FUNC":
            start = int(fields[1], 16) & ~thumb_bit
            size = int(fields[2], 0)
            # ELFv2 prints "[<localentry>: N]" before the section index.
            name = fields[-1].split("@", 1)[0]
            if start and size:
                ranges[name] = (start, start + size)
    return ranges


def frame_ranges(text):
    return [
        (int(lo, 16), int(hi, 16))
        for lo, hi in re.findall(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", text)
    ]


def check_elf_header(binary, arch):
    elf_class, machine, endian = ARCH_ELF[arch]
    headers = output("readelf", "-hWS", binary)
    for expected in (elf_class, machine, endian):
        if expected not in headers:
            sys.exit(f"{binary}: expected {expected!r} in ELF headers")
    return headers


def check_workload(binary, arch, variant, names):
    headers = check_elf_header(binary, arch)
    if variant == "-no-eh-frame-hdr" and ".eh_frame_hdr" in headers:
        sys.exit(f"{binary}: unexpected .eh_frame_hdr section")
    if variant == "-nocfi":
        eh, _, debug = frame_dump(binary).partition(
            "Contents of the .debug_frame section:"
        )
        all_ranges = frame_ranges(eh) + frame_ranges(debug)
        symbols = function_ranges(binary)
        for name in names:
            if name not in symbols:
                sys.exit(f"{binary}: missing function symbol {name}")
            start, end = symbols[name]
            if any(lo < end and start < hi for lo, hi in all_ranges):
                sys.exit(f"{binary}: unexpected CFI coverage for {name}")
        return

    if variant == "-exidx":
        eh, _, debug = frame_dump(binary).partition(
            "Contents of the .debug_frame section:"
        )
        if frame_ranges(eh) or frame_ranges(debug):
            sys.exit(f"{binary}: expected no .eh_frame or .debug_frame CFI")
        exidx = output("readelf", "-u", binary)
        for name in names:
            block = re.search(rf"^0x[0-9a-f]+ <{name}>:(.*?)(?:^0x|\Z)", exidx, re.M | re.S)
            # spin is a leaf, so its entry only says "finish".
            if not block or "cantunwind" in block[1].lower() or (name != "spin" and "r14}" not in block[1]):
                sys.exit(f"{binary}: missing .ARM.exidx unwind opcodes for {name}")
        return

    if variant == "-fp-arm":
        # The build keeps its unwind tables: -g gives every function
        # .debug_frame CFI.
        ranges = frame_ranges(frame_dump(binary))
        functions = function_ranges(binary)
        for name in names:
            if name not in functions or not covered(ranges, *functions[name]):
                sys.exit(f"{binary}: missing DWARF CFI for {name}")
        symbols = output("readelf", "-Ws", binary)
        for name in names:
            m = re.search(rf"^\s*\d+:\s+([0-9a-f]+)\s+\d+\s+FUNC\b.*\s{name}$", symbols, re.M)
            if not m or int(m[1], 16) & 3:
                sys.exit(f"{binary}: {name} must be an ARM-mode function")
            if name == "spin":
                continue
            code = output("llvm-objdump", "-d", "--no-show-raw-insn", f"--disassemble-symbols={name}", binary)
            if not re.search(r"\badd\s+(?:fp|r11), sp, #\d+", code):
                sys.exit(f"{binary}: {name} must set up fp (r11)")
        return

    if variant in ("-debugframe", "-debugframe-split"):
        eh, _, debug = frame_dump(binary).partition(
            "Contents of the .debug_frame section:"
        )
        if variant == "-debugframe-split":
            sidecar = Path(f"{binary}.debug")
            link = output("readelf", "-wkN", binary)
            if debug or sidecar.name not in link or not sidecar.is_file():
                sys.exit(f"{binary}: expected debug CFI only in {sidecar}")
            crc = re.search(r"CRC value: (0x[0-9a-f]+)", link)
            if not crc or int(crc[1], 16) != zlib.crc32(sidecar.read_bytes()):
                sys.exit(f"{binary}: debuglink CRC does not match {sidecar}")
            debug = frame_dump(sidecar, sidecar=True).partition(
                "Contents of the .debug_frame section:"
            )[2]
        eh_ranges = frame_ranges(eh)
        debug_ranges = frame_ranges(debug)
        symbols = function_ranges(binary)
        for name in names:
            if name not in symbols:
                sys.exit(f"{binary}: missing function symbol {name}")
            start, end = symbols[name]
            if any(lo < end and start < hi for lo, hi in eh_ranges):
                sys.exit(f"{binary}: unexpected .eh_frame coverage for {name}")
            if not any(lo <= start and end <= hi for lo, hi in debug_ranges):
                sys.exit(f"{binary}: missing .debug_frame coverage for {name}")


def riscv_instructions(binary, pc, code):
    """Split RV64GC code on instruction boundaries, keeping immediates signed."""
    offset = 0
    while offset < len(code):
        size = 4 if code[offset] & 3 == 3 else 2
        if offset + size > len(code):
            sys.exit(f"{binary}: truncated instruction at {pc + offset:#x}")
        word = int.from_bytes(code[offset : offset + size], "little", signed=True)
        yield pc + offset, word
        offset += size


def riscv_cj_offset(op):
    """CJ immediate. Instruction bits 12:2 are 11|4|9:8|10|6|7|3:1|5."""
    offset = (
        (op << 2 & 0x400) | (op >> 1 & 0x300) | (op << 1 & 0x80)
        | (op >> 1 & 0x40) | (op << 3 & 0x20) | (op >> 7 & 0x10) | (op >> 2 & 0xe)
    )
    return offset - (op >> 1 & 0x800)


def zcmp_pair_insn(kind, rlist, spimm):
    """Encode cm.push/cm.pop/cm.popret/cm.popretz. rlist 4..15, spimm 0..3."""
    high = {"push": 0xB8, "pop": 0xBA, "popretz": 0xBC, "popret": 0xBE}[kind]
    return (high << 8) | (rlist << 4) | (spimm << 2) | 2


def zcmt_insn(index):
    """Encode cm.jt (index < 32) or cm.jalt (index >= 32)."""
    return 0xA002 | (index << 2)


# ra and s0-s11 in the 112-byte __riscv_save_12-sized frame.
MILLICODE_SLOTS = {
    1: 104, 8: 96, 9: 88, 18: 80, 19: 72, 20: 64, 21: 56, 22: 48,
    23: 40, 24: 32, 25: 24, 26: 16, 27: 8,
}
# DW_CFA_def_cfa_expression: DW_OP_breg2 0, DW_OP_bregx (4096+0xC22), 64, DW_OP_plus.
VLENB_CFA = bytes((0x0F, 0x07, 0x72, 0x00, 0x92, 0xA2, 0x38, 0x40, 0x22))


def riscv_jump_target(insns, rd):
    """Resolve a linked JAL, C.J, C.JAL or AUIPC/JALR pair with the given link register."""
    if not insns:
        return None
    pc, op = insns[0]
    if len(insns) == 1 and op & 0xfff == (rd << 7) | 0x6f:  # jal
        offset = (
            (op >> 31) << 20 | (op & 0xff000) | (op >> 9 & 0x800) | (op >> 20 & 0x7fe)
        )
        return pc + offset
    if len(insns) == 1 and rd == 0 and op & 0xe003 == 0xa001:  # c.j
        return pc + riscv_cj_offset(op)
    if len(insns) == 1 and rd == 1 and op & 0xe003 == 0x2001:  # c.jal, RV32
        return pc + riscv_cj_offset(op)
    if len(insns) == 2 and op & 0x7f == 0x17:  # auipc + jalr
        base = op >> 7 & 31
        # GCC uses t1 for the address, Clang can use t0 for the save call.
        jalr = insns[1][1]
        if base in (5, 6) and jalr & 0xfffff == (base << 15) | (rd << 7) | 0x67:
            return (pc + (op & ~0xfff) + (jalr >> 20)) & ~1
    return None


def check_riscv_helpers(binary, code, symbols):
    start = symbols["riscv_save_restore"][0]
    insns = list(riscv_instructions(binary, start, code))
    entry = insns[:2] if insns and insns[0][1] & 0x7f == 0x17 else insns[:1]
    # Relaxation can turn the tail AUIPC/JALR into JAL x0 or C.J.
    tail = insns[-2:] if insns and insns[-1][1] & 0x7f == 0x67 else insns[-1:]
    for helper, jump, rd in (("save", entry, 5), ("restore", tail, 0)):
        # The _1 helpers save/restore ra and s0. libgcc may alias _0 to _1.
        name = f"__riscv_{helper}_1"
        if name not in symbols or riscv_jump_target(jump, rd) != symbols[name][0]:
            sys.exit(f"{binary}: expected riscv_save_restore to use {name} via x{rd}")


def riscv_addi_sp(op):
    if op & 0x707F != 0x13 or (op >> 7) & 31 != 2 or (op >> 15) & 31 != 2:
        return None
    return op >> 20


def riscv_mem_sp(op, store):
    """Return (register, offset) for sd/ld of sp, or None."""
    expect = 0x3023 if store else 0x3003
    if op & 0x707F != expect or (op >> 15) & 31 != 2:
        return None
    if store:
        imm = ((op >> 25) << 5) | ((op >> 7) & 0x1F)
        if imm & 0x800:
            imm -= 0x1000
        return (op >> 20) & 31, imm
    return (op >> 7) & 31, op >> 20


def riscv_call_at(insns, index, target, rd):
    one = riscv_jump_target(insns[index : index + 1], rd)
    two = riscv_jump_target(insns[index : index + 2], rd)
    if one == target:
        return 1
    if two == target:
        return 2
    return 0


def named_symbol(info, name):
    for line in info.splitlines():
        fields = line.split()
        if len(fields) >= 8 and fields[-1].split("@", 1)[0] == name:
            return int(fields[1], 16), int(fields[2])
    return None


def check_riscv_feature(binary, feature, untagged):
    info = output("readelf", "-AWs", binary)
    arch = re.search(r'Tag_RISCV_arch: "([^"]+)"', info)
    # C together with D is RV64GC, whose compressed subset includes Zcd.
    has_c = re.search(r"(?:^|_)c\d", arch[1] if arch else "")
    has_d = re.search(r"(?:^|_)d\d", arch[1] if arch else "")
    if not arch or "_zca" not in arch[1] or "_zcd" in arch[1] or (has_c and has_d):
        sys.exit(f"{binary}: expected Zca without Zcd")
    label = {"zcmp": "Zcmp", "zcmt": "Zcmt"}[feature]
    if f"_{feature}" not in arch[1] and untagged not in info:
        sys.exit(f"{binary}: missing {label} in Tag_RISCV_arch")
    return info


def check_riscv_zcmp(binary, code, symbols):
    check_riscv_feature(binary, "zcmp", "riscv_zcmp_untagged")
    start = symbols["riscv_zcmp"][0]
    insns = list(riscv_instructions(binary, start, code))
    if not code.startswith(b"\x52\xb8") or not code.endswith(b"\x52\xbe"):
        sys.exit(f"{binary}: expected cm.push/cm.popret with {{ra,s0}} and a 16-byte frame")
    if (len(insns) != 4 or insns[1][1] not in (0x4401, 0x413) or
            riscv_jump_target(insns[2:3], 1) != symbols["spin"][0]):
        sys.exit(f"{binary}: expected li s0,0 followed by jal ra,spin")


def check_riscv_zcmp_wide(binary, code, symbols):
    check_riscv_feature(binary, "zcmp", "riscv_zcmp_untagged")
    insns = list(riscv_instructions(binary, symbols["riscv_zcmp_wide"][0], code))
    half = [(pc, op & 0xFFFF) for pc, op in insns]
    pushes = [op for _, op in half if op == zcmp_pair_insn("push", 15, 0)]
    pops = [op for _, op in half if op == zcmp_pair_insn("pop", 15, 0)]
    if half[0][1] != zcmp_pair_insn("push", 15, 0) or half[-1][1] != zcmp_pair_insn("popretz", 15, 0):
        sys.exit(f"{binary}: expected cm.push and cm.popretz of {{ra,s0-s11}}")
    if pushes != [zcmp_pair_insn("push", 15, 0), zcmp_pair_insn("push", 15, 0)] or len(pops) != 1:
        sys.exit(f"{binary}: expected two cm.push and one cm.pop of a 112-byte frame")
    calls = []
    index = 0
    while index < len(insns):
        size = riscv_call_at(insns, index, symbols["spin"][0], 1)
        if size:
            calls.append(index)
            index += size
            continue
        index += 1
    if len(calls) != 2 or not any(op in (0x4401, 0x413) for _, op in insns):
        sys.exit(f"{binary}: expected li s0,0 and two jal ra,spin calls")


def check_riscv_millicode(binary, code, symbols):
    insns = list(riscv_instructions(binary, symbols["riscv_millicode"][0], code))
    if not insns or riscv_addi_sp(insns[0][1]) != -112:
        sys.exit(f"{binary}: expected riscv_millicode to open a 112-byte frame")
    call = next(
        (i for i in range(len(insns)) if riscv_call_at(insns, i, symbols["spin"][0], 1)),
        None,
    )
    if call is None:
        sys.exit(f"{binary}: expected riscv_millicode to call spin")
    span = riscv_call_at(insns, call, symbols["spin"][0], 1)
    def slots(ops, store):
        found = {}
        for op in ops:
            item = riscv_mem_sp(op, store)
            if item:
                found[item[0]] = item[1]
        return found
    before = [op for _, op in insns[:call]]
    after = [op for _, op in insns[call + span :]]
    if slots(before, True) != MILLICODE_SLOTS or slots(after, False) != MILLICODE_SLOTS:
        sys.exit(f"{binary}: expected ra and s0-s11 saved around spin")
    if 0x413 not in before:
        sys.exit(f"{binary}: expected riscv_millicode to clear s0")


def check_riscv_zcmt(binary, code, symbols, data, bias):
    info = check_riscv_feature(binary, "zcmt", "riscv_zcmt_untagged")
    table = named_symbol(info, "riscv_jvt")
    if not table or table[0] % 64 or table[1] < 33 * 8:
        sys.exit(f"{binary}: jvt table must be 64-byte aligned and hold index 32")
    entry = int.from_bytes(data[table[0] - bias + 32 * 8 :][:8], "little")
    if entry != symbols["spin"][0]:
        sys.exit(f"{binary}: jvt index 32 must point at spin")
    start, end = symbols["_start"]
    if b"\x73\x90\x72\x01" not in data[start - bias : end - bias]:
        sys.exit(f"{binary}: expected csrw jvt, t0")
    insns = list(riscv_instructions(binary, symbols["riscv_zcmt"][0], code))
    saved = [riscv_mem_sp(op, True) for _, op in insns]
    jalt = zcmt_insn(32) & 0xFFFF
    if (1, 8) not in saved or (8, 0) not in saved or not any(op & 0xFFFF == jalt for _, op in insns):
        sys.exit(f"{binary}: expected sd ra,8(sp), sd s0,0(sp), and cm.jalt 32")
    if 0x413 not in (op for _, op in insns):
        sys.exit(f"{binary}: expected riscv_zcmt to clear s0")


def check_riscv32_cjal(binary):
    headers = output("readelf", "-hWS", binary)
    if "ELF32" not in headers or "RISC-V" not in headers:
        sys.exit(f"{binary}: expected an ELF32 RISC-V binary")
    frames = frame_dump(binary)
    ranges = frame_ranges(frames)
    symbols = function_ranges(binary)
    for name in ("spin", "_start"):
        start, end = symbols[name]
        if not any(lo <= start and end <= hi for lo, hi in ranges):
            sys.exit(f"{binary}: missing CFI on {name}")
    text = re.search(r"\.text\s+PROGBITS\s+([0-9a-f]+)\s+([0-9a-f]+)", headers)
    bias = int(text[1], 16) - int(text[2], 16)
    start, end = symbols["riscv_c_jal"]
    if any(lo < end and start < hi for lo, hi in ranges):
        sys.exit(f"{binary}: unexpected CFI on riscv_c_jal")
    code = binary.read_bytes()[start - bias : end - bias]
    insns = list(riscv_instructions(binary, start, code))
    for index, (_, op) in enumerate(insns):
        if op & 0xFFFF == 0xC606 and riscv_jump_target(insns[index + 1 : index + 2], 1) == symbols["spin"][0]:
            return
    sys.exit(f"{binary}: expected c.swsp ra,12(sp) followed by c.jal spin")


def check_riscv_zicfiss(binary):
    """sspush ra with ra described only through ssp (DWARF 4113)."""
    headers = check_elf_header(binary, "riscv64")
    info = output("readelf", "-AWs", binary)
    arch = re.search(r'Tag_RISCV_arch: "([^"]+)"', info)
    if (not arch or "_zicfiss" not in arch[1]) and "riscv_zicfiss_untagged" not in info:
        sys.exit(f"{binary}: missing Zicfiss in Tag_RISCV_arch")
    symbols = function_ranges(binary)
    ranges = frame_ranges(frame_dump(binary))
    for name in ("_start", "riscv_zicfiss", "spin"):
        if not covered(ranges, *symbols[name]):
            sys.exit(f"{binary}: missing CFI on {name}")
    data, bias = text_image(binary, headers)
    start, end = symbols["riscv_zicfiss"]
    words = [int.from_bytes(data[pc - bias : pc - bias + 4], "little") for pc in range(start, end, 4)]
    # sspush ra first; ssrdp t0, ld ra,0(t0), sspopchk ra, ret last.
    if words[:1] != [0xCE104073] or words[-4:] != [0xCDC042F3, 0x0002B083, 0xCDC0C073, 0x00008067]:
        sys.exit(f"{binary}: unexpected riscv_zicfiss shadow stack sequence {[hex(w) for w in words]}")
    # The last rule for ra before the call to spin must be the ssp+0
    # expression, set right after sspush.
    fde = re.search(rf"FDE .* pc=0*{start:x}\.\.0*{end:x}\n((?:  .*\n)*)", output("readelf", "-wf", binary))
    pc, ra_rules = start, []
    for line in (fde[1] if fde else "").splitlines():
        advance = re.search(r"DW_CFA_advance_loc\d?: \d+ to ([0-9a-f]+)", line)
        if advance:
            pc = int(advance[1], 16)
        elif "r1 (ra)" in line:
            ra_rules.append((pc, line.strip()))
    cfi = output("readelf", "--debug-dump=frames-interp", binary)
    block = re.search(rf"pc=0*{start:x}\.\.0*{end:x}\n\s+LOC\s+(.+)\n((?:[0-9a-f]+ .*\n)+)", cfi)
    calls = [pc for pc, w in zip(range(start, end, 4), words) if w & 0xFFF == 0x0EF]
    if not block or len(calls) != 1:
        sys.exit(f"{binary}: expected one call in riscv_zicfiss with CFI rows")
    cols = block[1].split()
    rows = [(int(line.split()[0], 16), line.split()[1:]) for line in block[2].splitlines()]
    row = dict(zip(cols, next(r for a, r in reversed(rows) if a <= calls[0])))
    if row.get("CFA") != "sp+16" or row.get("ra") != "exp" or row.get("s0") != "c-16":
        sys.exit(f"{binary}: riscv_zicfiss at the call to spin got {row}")
    active = [rule for addr, rule in ra_rules if addr <= calls[0]]
    if (len(active) != 1 or ra_rules[0][0] != start + 4
            or not re.fullmatch(r"DW_CFA_expression: r1 \(ra\) \(DW_OP_bregx: 4113(?: \(ssp\))? 0\)", active[0])):
        sys.exit(f"{binary}: ra must be described as saved at ssp+0 right after sspush, got {ra_rules}")


def check_riscv_edge(binary, *, zcmp=False, standalone=None):
    if zcmp:
        standalone = standalone or "zcmp"
    headers = check_elf_header(binary, "riscv64")
    frames = frame_dump(binary)
    ranges = frame_ranges(frames)
    symbols = function_ranges(binary)
    # Only the wrapper should need fallback unwinding.
    for name in ("spin", "_start" if standalone else "main"):
        if name not in symbols:
            sys.exit(f"{binary}: missing function symbol {name}")
        start, end = symbols[name]
        if not any(lo <= start and end <= hi for lo, hi in ranges):
            sys.exit(f"{binary}: missing CFI on {name}")

    # Read linked bytes directly. Older disassemblers decode Zcmp as Zcd.
    text = re.search(r"\.text\s+PROGBITS\s+([0-9a-f]+)\s+([0-9a-f]+)", headers)
    if not text:
        sys.exit(f"{binary}: missing .text")
    bias = int(text[1], 16) - int(text[2], 16)
    data = binary.read_bytes()

    def nocfi(name):
        if name not in symbols:
            sys.exit(f"{binary}: missing function symbol {name}")
        start, end = symbols[name]
        if any(lo < end and start < hi for lo, hi in ranges):
            sys.exit(f"{binary}: unexpected CFI on {name}")
        return data[start - bias : end - bias]

    if standalone == "zcmp":
        check_riscv_zcmp(binary, nocfi("riscv_zcmp"), symbols)
        return
    if standalone == "zcmp_wide":
        check_riscv_zcmp_wide(binary, nocfi("riscv_zcmp_wide"), symbols)
        return
    if standalone == "zcmt":
        check_riscv_zcmt(binary, nocfi("riscv_zcmt"), symbols, data, bias)
        return

    if "DW_CFA_def_cfa_expression" not in frames or "DW_CFA_remember_state" not in frames:
        sys.exit(f"{binary}: missing riscv_vec_epilogue CFI directives")
    if VLENB_CFA not in data:
        sys.exit(f"{binary}: missing sp + vlenb + 64 CFA expression")
    nocfi("riscv_nocfi_fp")
    nocfi("riscv_sigreturn_tramp")
    if b"\x06\xe4\x82\x92" not in nocfi("riscv_c_jalr"):
        sys.exit(f"{binary}: expected c.sdsp ra,8(sp) followed by c.jalr t0")
    check_riscv_helpers(binary, nocfi("riscv_save_restore"), symbols)
    check_riscv_millicode(binary, nocfi("riscv_millicode"), symbols)


def check_edge(directory, arch):
    if arch == "aarch64":
        binary = directory / "edge-aarch64"
        check_elf_header(binary, arch)
        frames = output("readelf", "-wf", binary)
        if "DW_OP_bregx: 46" not in frames:
            sys.exit(f"{binary}: missing UNW_AARCH64_VG (reg 46) CFA expression")
        symbols = function_ranges(binary)
        eh_ranges = frame_ranges(frames)
        for name in ("aarch64_frameless_lr", "aarch64_sigreturn_tramp"):
            start, end = symbols[name]
            if any(lo < end and start < hi for lo, hi in eh_ranges):
                sys.exit(f"{binary}: unexpected CFI on {name}")
        syms_text = output("readelf", "-Ws", binary)
        if "aarch64_sigreturn_svc_insn" not in syms_text:
            sys.exit(f"{binary}: missing aarch64_sigreturn_svc_insn label")
    elif arch == "armhf":
        binary = directory / "edge-armhf"
        check_elf_header(binary, arch)
        frames = output("readelf", "-wf", binary)
        if not re.search(r"DW_CFA_register:\s+r14\b.*\br64\b", frames):
            sys.exit(f"{binary}: missing DW_CFA_register r14 -> r64 (s0) rule")
        exidx = output("readelf", "-u", binary)
        if not re.search(r"<arm_cantunwind_leaf>.*\[cantunwind\]", exidx, re.I):
            sys.exit(f"{binary}: missing CANTUNWIND EXIDX entry for arm_cantunwind_leaf")
        if "arm_sigreturn_svc_insn" not in output("readelf", "-Ws", binary):
            sys.exit(f"{binary}: missing arm_sigreturn_svc_insn label")
    elif arch == "riscv64":
        check_riscv_edge(directory / "edge-riscv64")
        check_riscv_edge(directory / "edge-riscv64-zcmp", zcmp=True)
        check_riscv_edge(directory / "edge-riscv64-zcmp-wide", standalone="zcmp_wide")
        check_riscv_edge(directory / "edge-riscv64-zcmt", standalone="zcmt")
        check_riscv32_cjal(directory / "edge-riscv32-cjal")
        check_riscv_zicfiss(directory / "edge-riscv64-zicfiss")
    elif arch == "m32":
        binary = directory / "edge-m32"
        headers = check_elf_header(binary, arch)
        frames = output("readelf", "-wf", binary)
        symbols = function_ranges(binary)
        eh_ranges = frame_ranges(frames)
        for name in (
            "x86_ebp_below_sp",
            "x86_ebp_zero_outer",
            "x86_rt_sigreturn_tramp",
            "x86_sigreturn_tramp",
            "x86_adj_rt_sigreturn_tramp",
            "x86_adj_sigreturn_tramp",
        ):
            start, end = symbols[name]
            if any(lo < end and start < hi for lo, hi in eh_ranges):
                sys.exit(f"{binary}: unexpected CFI on {name}")
        if not covered(eh_ranges, *symbols["x86_ebp_zero_caller"]):
            sys.exit(f"{binary}: missing CFI on x86_ebp_zero_caller")
        syms_text = output("readelf", "-Ws", binary)
        for label in (
            "x86_rt_sigreturn_int80",
            "x86_sigreturn_mov",
            "x86_sigreturn_int80",
            "x86_adj_rt_sigreturn_int80",
            "x86_adj_sigreturn_mov",
            "x86_adj_sigreturn_int80",
            "scenario_sa_restorer",
            "scenario_sa_restorer_adj",
        ):
            if label not in syms_text:
                sys.exit(f"{binary}: missing {label} symbol")
        image, bias = text_image(binary, headers)
        legacy_bytes = b"\x58\xb8\x77\x00\x00\x00\xcd\x80"
        rt_bytes = b"\xb8\xad\x00\x00\x00\xcd\x80"
        for name, want in (
            ("x86_sigreturn_tramp", legacy_bytes),
            ("x86_adj_sigreturn_tramp", legacy_bytes),
            ("x86_rt_sigreturn_tramp", rt_bytes),
            ("x86_adj_rt_sigreturn_tramp", rt_bytes),
        ):
            start, end = symbols[name]
            got = image[start - bias : end - bias]
            if got != want:
                sys.exit(f"{binary}: {name} bytes {got.hex()}, expected {want.hex()}")
        if symbols["x86_adj_sigreturn_tramp"][1] != symbols["x86_adj_rt_sigreturn_tramp"][0]:
            sys.exit(f"{binary}: adjacent restorers are not contiguous")
        leg_lo, leg_hi = symbols["x86_sigreturn_tramp"]
        rt_lo, rt_hi = symbols["x86_rt_sigreturn_tramp"]
        if leg_hi == rt_lo or rt_hi == leg_lo:
            sys.exit(f"{binary}: separated control restorers must not be adjacent")
        all_syms = function_ranges(binary)
        for name, (req_syms, forbidden_syms) in (
            ("scenario_sa_restorer", (
                ("x86_rt_sigreturn_tramp", "x86_sigreturn_tramp", "x86_rt_sig_handler", "x86_legacy_sig_handler"),
                ("x86_adj_rt_sigreturn_tramp", "x86_adj_sigreturn_tramp"),
            )),
            ("scenario_sa_restorer_adj", (
                ("x86_adj_rt_sigreturn_tramp", "x86_adj_sigreturn_tramp", "x86_adj_rt_sig_handler", "x86_adj_legacy_sig_handler"),
                ("x86_rt_sigreturn_tramp", "x86_sigreturn_tramp"),
            )),
        ):
            refs = i386_referenced_addrs(
                output("objdump", "-d", "--no-show-raw-insn", f"--disassemble={name}", binary)
            )
            for sym in req_syms:
                if all_syms[sym][0] not in refs:
                    sys.exit(f"{binary}: {name} does not reference {sym}")
            for sym in forbidden_syms:
                if all_syms[sym][0] in refs:
                    sys.exit(f"{binary}: {name} must not reference {sym}")
        leaves = ("x86_rt_spin", "x86_legacy_spin", "x86_adj_rt_spin", "x86_adj_legacy_spin")
        leaf_addrs = [all_syms[leaf][0] for leaf in leaves]
        if len(set(leaf_addrs)) != len(leaves):
            sys.exit(f"{binary}: restorer handler leaves must have distinct addresses")
        for handler, leaf in (
            ("x86_rt_sig_handler", "x86_rt_spin"),
            ("x86_legacy_sig_handler", "x86_legacy_spin"),
            ("x86_adj_rt_sig_handler", "x86_adj_rt_spin"),
            ("x86_adj_legacy_sig_handler", "x86_adj_legacy_spin"),
        ):
            h_code = output("objdump", "-d", "--no-show-raw-insn", f"--disassemble={handler}", binary)
            if not re.search(rf"\bcall\s+[0-9a-f]+\s+<{re.escape(leaf)}>", h_code):
                sys.exit(f"{binary}: {handler} does not call {leaf}")
        debug_info = output("readelf", "--debug-dump=info", binary)
        if "spin_body" in debug_info:
            sys.exit(f"{binary}: unexpected spin_body inline helper in DWARF info")
        inlined = inlined_subroutines_in_functions(debug_info, ("spin", *leaves))
        if inlined:
            sys.exit(f"{binary}: unexpected DW_TAG_inlined_subroutine in leaf functions: {sorted(inlined)}")
        check_m32_thunks(binary, frames, symbols, eh_ranges)


def inlined_subroutines_in_functions(debug_info_text, func_names):
    """Return subset of func_names whose DWARF subprogram contains DW_TAG_inlined_subroutine."""
    targets = set(func_names)
    found = set()
    sub_depth = None
    sub_name = None
    has_inline = False
    cur_depth = None
    die_re = re.compile(r"^\s*<(\d+)><[0-9a-fA-F]+>:.*\((DW_TAG_[A-Za-z0-9_]+)\)\s*$")
    name_re = re.compile(r"DW_AT_name\s*:\s*(?:\([^)]*\):\s*)?(.+)$")

    def flush():
        if sub_name in targets and has_inline:
            found.add(sub_name)

    for line in debug_info_text.splitlines():
        m_die = die_re.match(line)
        if m_die:
            depth, tag = int(m_die[1]), m_die[2]
            cur_depth = depth
            if sub_depth is not None and depth <= sub_depth:
                flush()
                sub_depth = None
                sub_name = None
                has_inline = False
            if tag == "DW_TAG_subprogram":
                sub_depth = depth
                sub_name = None
                has_inline = False
            elif sub_depth is not None and tag == "DW_TAG_inlined_subroutine":
                has_inline = True
            continue
        if sub_depth is not None and cur_depth == sub_depth:
            m_name = name_re.search(line)
            if m_name:
                sub_name = m_name[1].strip()
    if sub_depth is not None:
        flush()
    return found


def i386_referenced_addrs(disasm):
    """Collect absolute code addresses referenced via PIE GOT-relative LEA or immediates."""
    addrs = set()
    thunk = re.search(
        r"call\s+[0-9a-f]+\s+<__x86\.get_pc_thunk\.([a-z0-9]+)>\s*\n\s*([0-9a-f]+):\s+add\s+\$0x([0-9a-f]+),%e\1\b",
        disasm,
    )
    if thunk:
        reg = f"%e{thunk[1]}"
        got_base = (int(thunk[2], 16) + int(thunk[3], 16)) & 0xFFFFFFFF
        for disp in re.findall(rf"\blea\s+(-?0x[0-9a-f]+)\({reg}\),", disasm):
            addrs.add((got_base + int(disp, 16)) & 0xFFFFFFFF)
    for imm in re.findall(r"\$0x([0-9a-f]+)\b", disasm):
        addrs.add(int(imm, 16))
    return addrs


def check_m32_thunks(binary, frames, symbols, eh_ranges):
    """Check the PC thunk loops and the vDSO syscall loop in edge-m32."""
    # GCC's comdat copy of the thunk, which the linker may keep instead of
    # ours, has no symbol size.
    thunk = re.search(r"^\s*\d+: ([0-9a-f]+)\s+\d+ FUNC .* __x86\.get_pc_thunk\.si$",
                      output("readelf", "-Ws", binary), re.M)
    start = int(thunk[1], 16) if thunk else 0
    fde = re.search(rf"^[0-9a-f]+ [0-9a-f]+ [0-9a-f]+ FDE cie=([0-9a-f]+) pc=0*{start:x}\.\.[0-9a-f]+\n((?:  .*\n)*)",
                    frames, re.M)
    if not start or not fde:
        sys.exit(f"{binary}: missing CFI on __x86.get_pc_thunk.si")
    # The thunk keeps the CIE's entry rules: CFA esp+4, return address at CFA-4.
    cie = re.search(rf"^{fde[1]} [0-9a-f]+ [0-9a-f]+ CIE\n((?:  .*\n)*)", frames, re.M)
    if (set(fde[2].split("\n")) - {"", "  DW_CFA_nop"} or not cie
            or "DW_CFA_def_cfa: r4 (esp) ofs 4" not in cie[1] or "DW_CFA_offset: r8 (eip) at cfa-4" not in cie[1]):
        sys.exit(f"{binary}: __x86.get_pc_thunk.si must keep CFA esp+4 and the return address at CFA-4")
    nocfi = symbols["x86_nocfi_pc_thunk"]
    if overlaps(eh_ranges, *nocfi):
        sys.exit(f"{binary}: unexpected CFI on x86_nocfi_pc_thunk")
    for loop, callee in (("x86_thunk_loop", "__x86.get_pc_thunk.si"),
                         ("x86_nocfi_thunk_loop", "x86_nocfi_pc_thunk")):
        if not covered(eh_ranges, *symbols[loop]):
            sys.exit(f"{binary}: missing CFI on {loop}")
        code = output("objdump", "-d", "--no-show-raw-insn", f"--disassemble={loop}", binary)
        if not re.search(r"xor\s+%ebp,%ebp", code) or not re.search(rf"\bcall\s+[0-9a-f]+ <{re.escape(callee)}>", code):
            sys.exit(f"{binary}: {loop} must clear %ebp and call {callee}")
    for scenario, callee in (("scenario_pc_thunk", "x86_thunk_loop"),
                             ("scenario_pc_thunk_nocfi", "x86_nocfi_thunk_loop"),
                             ("scenario_vdso_syscall", "syscall")):
        code = output("objdump", "-d", "--no-show-raw-insn", f"--disassemble={scenario}", binary)
        if not re.search(rf"\bcall\s+[0-9a-f]+ <{callee}(?:@plt)?>", code):
            sys.exit(f"{binary}: {scenario} must call {callee}")


def text_image(binary, headers):
    text = re.search(r"\.text\s+PROGBITS\s+([0-9a-f]+)\s+([0-9a-f]+)", headers)
    if not text:
        sys.exit(f"{binary}: missing .text")
    bias = int(text[1], 16) - int(text[2], 16)
    return binary.read_bytes(), bias


def covered(ranges, start, end):
    return any(lo <= start and end <= hi for lo, hi in ranges)


def overlaps(ranges, start, end):
    return any(lo < end and start < hi for lo, hi in ranges)


def check_s390x_edge(binary):
    headers = check_elf_header(binary, "s390x")
    if ".eh_frame_hdr" in headers or ".eh_frame" not in headers:
        sys.exit(f"{binary}: expected .eh_frame without .eh_frame_hdr")
    frames = frame_dump(binary)
    ranges = frame_ranges(frames)
    symbols = function_ranges(binary)
    for name in ("spin", "_start"):
        if not covered(ranges, *symbols[name]):
            sys.exit(f"{binary}: missing CFI on {name}")
    start, end = symbols["s390x_backchain"]
    if overlaps(ranges, start, end):
        sys.exit(f"{binary}: unexpected CFI on s390x_backchain")
    data, bias = text_image(binary, headers)
    code = data[start - bias : end - bias]
    tramp = data[symbols["s390x_sigreturn_tramp"][0] - bias : symbols["s390x_sigreturn_tramp"][1] - bias]
    if b"\xeb\xef\xf0\x70\x00\x24" not in code or b"\xe3\x10\xf0\x00\x00\x24" not in code:
        sys.exit(f"{binary}: expected stmg r14,r15 and a back chain at 0(r15)")
    if b"\xe3\xf0\xf0\x00\x00\x04" not in code:
        sys.exit(f"{binary}: expected the frame to be restored from the back chain")
    if tramp != b"\xa7\x19\x00\xad\x0a\x00":
        sys.exit(f"{binary}: expected lghi r1,173; svc 0")


S390X_FRAME_CODE = {
    "s390x_rt_sigreturn_tramp": b"\x0a\xad",  # svc 173
    "s390x_sigreturn_tramp": b"\x0a\x77",  # svc 119
    # stmg %r14,%r15,136(%r15); lgr %r1,%r15; aghi %r15,-160;
    # stg %r1,152(%r15); lghi %r11,0
    "s390x_packed": b"\xeb\xef\xf0\x88\x00\x24\xb9\x04\x00\x1f\xa7\xfb\xff\x60"
                    b"\xe3\x10\xf0\x98\x00\x24\xa7\xb9\x00\x00",
}


def check_s390x_frames(binary):
    """Signal returns through svc 173 and svc 119, and a packed-stack frame."""
    headers = check_elf_header(binary, "s390x")
    ranges = frame_ranges(frame_dump(binary))
    symbols = function_ranges(binary)
    data, bias = text_image(binary, headers)
    for name, prefix in S390X_FRAME_CODE.items():
        start, end = symbols[name]
        if overlaps(ranges, start, end) or not data[start - bias : end - bias].startswith(prefix):
            sys.exit(f"{binary}: {name} must be CFI-less and start with {prefix.hex()}")
    for name in ("_start", "s390x_sig_loop", "s390x_rt_handler", "s390x_legacy_handler",
                 "spin", "spin_rt", "spin_legacy"):
        if not covered(ranges, *symbols[name]):
            sys.exit(f"{binary}: missing CFI on {name}")
    code = output("llvm-objdump", "-d", "--no-show-raw-insn", binary)
    for handler, leaf in (("s390x_rt_handler", "spin_rt"), ("s390x_legacy_handler", "spin_legacy")):
        call = re.search(rf"^\s*([0-9a-f]+):\s+brasl\s+%r14, 0x0*{symbols[leaf][0]:x}\b", code, re.M)
        cols = frame_columns_at(binary, int(call[1], 16)) if call else {}
        if cols.get("CFA") != "r15+320" or cols.get("ra") != "c-48":
            sys.exit(f"{binary}: {handler} at the call to {leaf} got {cols}")
    # s390x_packed calls spin and returns through the packed back chain.
    packed = re.search(r"<s390x_packed>:\n((?:.*\n)*?)\n", code + "\n")
    packed_insns = [" ".join(m[1].split()) for m in re.finditer(r"^\s*[0-9a-f]+:\s+(.*)$", packed[1] if packed else "", re.M)]
    if packed_insns != ["stmg %r14, %r15, 136(%r15)", "lgr %r1, %r15", "aghi %r15, -160", "stg %r1, 152(%r15)",
                        "lghi %r11, 0", f"brasl %r14, 0x{symbols['spin'][0]:x}", "lg %r15, 152(%r15)",
                        "lg %r14, 136(%r15)", "br %r14"]:
        sys.exit(f"{binary}: unexpected s390x_packed code {packed_insns}")
    # Each loop iteration sends SIGUSR1 and SIGUSR2 to the process itself.
    loop = re.search(r"<s390x_sig_loop>:\n((?:.*\n)*?)\n", code + "\n")
    loop_insns = [" ".join(m[1].split()) for m in re.finditer(r"^\s*[0-9a-f]+:\s+(.*)$", loop[1] if loop else "", re.M)]
    if loop_insns[3:11] != ["svc 20", "lgr %r13, %r2", "lgr %r2, %r13", "lghi %r3, 10", "svc 37",
                            "lgr %r2, %r13", "lghi %r3, 12", "svc 37"]:
        sys.exit(f"{binary}: s390x_sig_loop must send SIGUSR1 and SIGUSR2 to itself, got {loop_insns}")
    # rt_sigaction installs both handlers: SIGUSR1 with SA_SIGINFO and the
    # svc 173 restorer, SIGUSR2 without it and with the svc 119 restorer.
    actions = re.findall(r"lghi\s+%r2, (\d+)\n.*larl\s+%r3, 0x([0-9a-f]+)(?:\n.*){3}svc\s+174", code)
    data_hdr = re.search(r"\.data\s+PROGBITS\s+([0-9a-f]+)\s+([0-9a-f]+)", headers)
    if len(actions) != 2 or not data_hdr:
        sys.exit(f"{binary}: expected two rt_sigaction calls")
    data_bias = int(data_hdr[1], 16) - int(data_hdr[2], 16)
    want = {
        "10": (symbols["s390x_rt_handler"][0], 4 | 0x04000000, symbols["s390x_rt_sigreturn_tramp"][0]),
        "12": (symbols["s390x_legacy_handler"][0], 0x04000000, symbols["s390x_sigreturn_tramp"][0]),
    }
    for sig, addr in actions:
        pos = int(addr, 16) - data_bias
        got = tuple(int.from_bytes(data[pos + i : pos + i + 8], "big") for i in (0, 8, 16))
        if got != want.get(sig):
            sys.exit(f"{binary}: unexpected sigaction for signal {sig}: {got}")


def check_loongarch_edge(binary):
    headers = check_elf_header(binary, "loongarch64")
    frames = frame_dump(binary)
    if not re.search(r"Return address column: 1\b", frames) or not re.search(
        r"DW_CFA_def_cfa: r3(?: \(\$sp\))? ofs 0\b", frames
    ):
        sys.exit(f"{binary}: CIE must start at r3 with ra in r1")
    ranges = frame_ranges(frames)
    symbols = function_ranges(binary)
    for name in ("spin", "_start"):
        if not covered(ranges, *symbols[name]):
            sys.exit(f"{binary}: missing CFI on {name}")
    start, end = symbols["la_frame"]
    if overlaps(ranges, start, end):
        sys.exit(f"{binary}: unexpected CFI on la_frame")
    data, bias = text_image(binary, headers)
    code = data[start - bias : end - bias]
    if b"\x61\x20\xc0\x29" not in code or b"\x76\x00\xc0\x29" not in code or b"\x16\x00\x15\x00" not in code:
        sys.exit(f"{binary}: expected ra and fp saved, then fp cleared")


def check_ppc64le_edge(binary):
    headers = output("readelf", "-hWS", binary)
    for expected in ("ELF64", "PowerPC64", "2's complement, little endian"):
        if expected not in headers:
            sys.exit(f"{binary}: expected {expected!r} in ELF headers")
    symbols_text = output("readelf", "-Ws", binary)
    if "[<localentry>: 8]" not in symbols_text:
        sys.exit(f"{binary}: ppc_entry local entry must be 8 bytes past the global entry")
    frames = frame_dump(binary)
    ranges = frame_ranges(frames)
    symbols = function_ranges(binary)
    start, end = symbols["ppc_entry"]
    if not any(lo == start + 8 and end <= hi for lo, hi in ranges):
        sys.exit(f"{binary}: CFI must begin at the local entry, not the TOC setup")
    if any(lo < start + 8 and start < hi for lo, hi in ranges):
        sys.exit(f"{binary}: the global entry must stay outside every FDE")
    ppc_fde = re.search(
        rf"FDE .* pc=0*{start + 8:x}\.\.0*{end:x}\n(.*?)(?:\n\n|\Z)",
        frames,
        re.S,
    )
    if (
        not ppc_fde
        or "DW_CFA_def_cfa_offset: 32" not in ppc_fde[1]
        or not re.search(r"r65.*cfa\+16", ppc_fde[1])
    ):
        sys.exit(f"{binary}: ppc_entry FDE missing CFA+32 or LR save at cfa+16")
    for name in ("spin", "_start"):
        if not covered(ranges, *symbols[name]):
            sys.exit(f"{binary}: missing CFI on {name}")
    if "ppc_backchain" not in symbols:
        sys.exit(f"{binary}: missing CFI-less ppc_backchain symbol")
    bc_start, bc_end = symbols["ppc_backchain"]
    if overlaps(ranges, bc_start, bc_end):
        sys.exit(f"{binary}: unexpected CFI on ppc_backchain")


PPC_SAVEGPR = (
    ("_savegpr0_29", ("std 29, -24(1)", "std 30, -16(1)", "std 31, -8(1)", "std 0, 16(1)", "blr")),
    ("_restgpr0_29", ("ld 0, 16(1)", "ld 29, -24(1)", "mtlr 0", "ld 30, -16(1)", "ld 31, -8(1)", "blr")),
)


def check_ppc64le_savegpr(binary):
    """Out-of-line save and restore routines without CFI around a CFI frame."""
    check_elf_header(binary, "ppc64le")
    ranges = frame_ranges(frame_dump(binary))
    symbols = function_ranges(binary)
    code = output("llvm-objdump", "-d", "--no-show-raw-insn", binary)

    def insns(name):
        block = re.search(rf"<{name}>:\n((?:[0-9a-f]+:.*\n)*)", code)
        return [line.split(":", 1)[1].strip() for line in block[1].splitlines()] if block else []

    for name, body in PPC_SAVEGPR:
        if overlaps(ranges, *symbols[name]) or tuple(insns(name)) != body:
            sys.exit(f"{binary}: {name} must be the ABI sample routine without CFI")
    for name in ("_start", "ppc_save_loop", "ppc_save_frame", "spin"):
        if not covered(ranges, *symbols[name]):
            sys.exit(f"{binary}: missing CFI on {name}")
    frame = insns("ppc_save_frame")
    calls = re.findall(r"^([0-9a-f]+):\s+bl 0x[0-9a-f]+ <(\w+)>", code, re.M)
    pcs = {callee: int(addr, 16) for addr, callee in calls}
    if (frame[:3] != ["mflr 0", f"bl 0x{symbols['_savegpr0_29'][0]:x} <_savegpr0_29>", "stdu 1, -64(1)"]
            or frame[-2:] != ["addi 1, 1, 64", f"b 0x{symbols['_restgpr0_29'][0]:x} <_restgpr0_29>"]):
        sys.exit(f"{binary}: ppc_save_frame must call _savegpr0_29 and tail-branch to _restgpr0_29")
    # In _savegpr0_29 the frame's return address is still in r0; at spin it
    # is saved, and after the frame is freed the CFA is r1 again.
    for pc, want in (
        (pcs["_savegpr0_29"], {"CFA": "r1+0", "ra": "r0"}),
        (pcs["spin"], {"CFA": "r1+64", "r29": "c-24", "r30": "c-16", "r31": "c-8", "ra": "c+16"}),
        (symbols["ppc_save_frame"][1] - 4, {"CFA": "r1+0", "ra": "c+16"}),
        # ppc_save_loop and _start, where their callees return.
        (pcs["ppc_save_frame"], {"CFA": "r1+32", "ra": "c+16"}),
        (pcs["ppc_save_loop"], {"CFA": "r1+0", "ra": "u"}),
    ):
        cols = frame_columns_at(binary, pc)
        if any(cols.get(k) != v for k, v in want.items()):
            sys.exit(f"{binary}: ppc_save_frame at {pc:#x} expected {want}, got {cols}")


def check_arm_exidx_hole(binary):
    headers = output("readelf", "-h", binary)
    if "ELF32" not in headers or "ARM" not in headers:
        sys.exit(f"{binary}: expected an ELF32 ARM binary")
    exidx = output("readelf", "-u", binary)
    first = re.search(r"^0x([0-9a-f]+) <", exidx, re.M)
    if not first:
        sys.exit(f"{binary}: missing .ARM.exidx entries")
    symbols = function_ranges(binary)
    if symbols["before_exidx"][0] >= int(first[1], 16):
        sys.exit(f"{binary}: .ARM.exidx must start after before_exidx")


def check_arm_interwork(binary):
    headers = output("readelf", "-h", binary)
    if "ELF32" not in headers or "ARM" not in headers:
        sys.exit(f"{binary}: expected an ELF32 ARM binary")
    syms = output("readelf", "-Ws", binary)
    sym_addr = {}
    for name in ("arm_outer", "thumb_mid", "arm_leaf"):
        m = re.search(rf"^\s*\d+:\s+([0-9a-f]+)\s+\d+\s+FUNC\b.*\b{name}$", syms, re.M)
        if not m:
            sys.exit(f"{binary}: missing FUNC symbol {name}")
        sym_addr[name] = int(m[1], 16)
    if sym_addr["arm_outer"] & 3 or sym_addr["arm_leaf"] & 3:
        sys.exit(f"{binary}: expected 4-byte aligned ARM addresses for arm_outer/arm_leaf")
    if (sym_addr["thumb_mid"] & 1) != 1:
        sys.exit(f"{binary}: expected odd Thumb symbol address for thumb_mid, got {sym_addr['thumb_mid']:#x}")
    exidx = output("readelf", "-u", binary)
    thumb_even = sym_addr["thumb_mid"] & ~1
    if not re.search(rf"^0x0*{thumb_even:x} <thumb_mid>:", exidx, re.M):
        sys.exit(f"{binary}: missing even .ARM.exidx entry for thumb_mid at {thumb_even:#x}")
    for name in ("arm_outer", "arm_leaf"):
        if f"<{name}>:" not in exidx:
            sys.exit(f"{binary}: missing .ARM.exidx entry for {name}")
    thumb_block = re.search(rf"^0x0*{thumb_even:x} <thumb_mid>:(.*?)(?:^0x|\Z)", exidx, re.M | re.S)
    if not thumb_block or "vsp = vsp + 28" not in thumb_block[1] or "pop {r4, r5, r14}" not in thumb_block[1]:
        sys.exit(f"{binary}: thumb_mid .ARM.exidx missing expected 8-byte-aligned .pad #28 / .save {{r4, r5, lr}} opcodes")
    dis = output("llvm-objdump", "-d", "--disassemble-symbols=arm_outer,thumb_mid", binary)
    if not re.search(rf"\bblx\s+0x0*{thumb_even:x}\s+<thumb_mid>", dis):
        sys.exit(f"{binary}: arm_outer missing blx targeting thumb_mid ({thumb_even:#x})")
    if not re.search(rf"\bblx\s+0x0*{sym_addr['arm_leaf']:x}\s+<arm_leaf>", dis):
        sys.exit(f"{binary}: thumb_mid missing blx targeting arm_leaf ({sym_addr['arm_leaf']:#x})")


EHABI_OPCODES = {
    "ehabi_vsave": ("0xc9 0x81 pop {D8-D9}", "0xa8      pop {r4, r14}"),
    "ehabi_fstmfdx": ("0xb3 0x81 pop {D8-D9}", "0xa9      pop {r4, r5, r14}"),
    "ehabi_setfp": ("0x9b      vsp = r11", "0x40      vsp = vsp - 4", "pop {r4, r11, r14}"),
    "ehabi_bigpad": ("0xb2 0x8f 0x01 vsp = vsp + 1088", "0xa8      pop {r4, r14}"),
    "ehabi_long": ("Compact model index: 1", "0x02      vsp = vsp + 12", "0xa9      pop {r4, r5, r14}"),
    "ehabi_generic": ("Personality routine:",),
}
# Each function's instructions up to the call to spin, which the opcodes
# above must undo exactly.
EHABI_CODE = {
    "ehabi_vsave": ("push {r4, lr}", "vpush {d8, d9}", "vmov.f64 d8, #1.000000e+00", "vmov.f64 d9, #2.000000e+00"),
    "ehabi_fstmfdx": ("push {r4, r5, lr}", "sub sp, sp, #4", "vpush {d8, d9}"),
    "ehabi_setfp": ("push {r4, r11, lr}", "add r11, sp, #4", "mov r4, sp", "bic r4, r4, #63", "sub sp, r4, #64"),
    "ehabi_bigpad": ("push {r4, lr}", "sub sp, sp, #1088"),
    "ehabi_long": ("push {r4, r5, lr}", "sub sp, sp, #12"),
    "ehabi_generic": ("push {r4, lr}", "sub sp, sp, #8"),
}


def check_arm_ehabi(binary):
    headers = output("readelf", "-h", binary)
    if "ELF32" not in headers or "ARM" not in headers:
        sys.exit(f"{binary}: expected an ELF32 ARM binary")
    eh, _, debug = frame_dump(binary).partition("Contents of the .debug_frame section:")
    if frame_ranges(eh) or frame_ranges(debug):
        sys.exit(f"{binary}: expected no DWARF CFI")
    exidx = output("readelf", "-u", binary)
    symbols = function_ranges(binary)
    for name, tokens in EHABI_OPCODES.items():
        block = re.search(rf"^0x([0-9a-f]+) <{name}>:(.*?)(?:^0x|\Z)", exidx, re.M | re.S)
        if not block or int(block[1], 16) != symbols[name][0] or any(t not in block[2] for t in tokens):
            sys.exit(f"{binary}: {name} .ARM.exidx entry must contain {tokens}")
        code = output("llvm-objdump", "-d", "--no-show-raw-insn", f"--disassemble-symbols={name}", binary)
        insns = [" ".join(m[1].split("@")[0].split()) for m in re.finditer(r"^\s*[0-9a-f]+:\s+(.*)$", code, re.M)]
        call = next((i for i, insn in enumerate(insns) if re.fullmatch(r"bl 0x[0-9a-f]+ <spin>", insn)), None)
        if call is None or tuple(insns[:call]) != EHABI_CODE[name]:
            sys.exit(f"{binary}: {name} does not match its unwind opcodes: {insns[:call]}")
    # ehabi_generic: prel31 to __gxx_personality_v0, then the opcode word with
    # no extra words (vsp += 8, pop {r4, r14}, finish) and a zero LSDA.
    entry = re.search(r"^0x[0-9a-f]+ <ehabi_generic>: @0x([0-9a-f]+)\n\s+Personality routine: "
                      r"0x([0-9a-f]+) <__gxx_personality_v0>", exidx, re.M)
    extab = re.search(r"\.ARM\.extab\s+PROGBITS\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)",
                      output("readelf", "-WS", binary))
    if not entry or not extab:
        sys.exit(f"{binary}: ehabi_generic must use __gxx_personality_v0 from .ARM.extab")
    pos = int(entry[1], 16) - int(extab[1], 16) + int(extab[2], 16)
    words = binary.read_bytes()[pos + 4 : pos + 12]
    if words != bytes([0xB0, 0xA8, 0x01, 0x00, 0, 0, 0, 0]):
        sys.exit(f"{binary}: unexpected ehabi_generic opcodes and LSDA {words.hex()}")


def check_x32_edge(binary):
    headers = output("readelf", "-hWS", binary)
    if "ELF32" not in headers or "Advanced Micro Devices X86-64" not in headers:
        sys.exit(f"{binary}: expected ELF32 and EM_X86_64")
    data, bias = text_image(binary, headers)
    symbols = function_ranges(binary)
    start, end = symbols["_start"]
    if b"\xe8" not in data[start - bias : end - bias]:
        sys.exit(f"{binary}: expected _start to call spin")


def check_gcs_edge(binary):
    headers = check_elf_header(binary, "aarch64")
    data, bias = text_image(binary, headers)
    symbols = function_ranges(binary)
    start, end = symbols["gcs_frame"]
    # gcsstr x30, [sp]
    if b"\xfe\x0f\x1f\xd9" not in data[start - bias : end - bias]:
        sys.exit(f"{binary}: expected gcsstr x30, [sp]")


def function_cfi(binary, name):
    check_elf_header(binary, "aarch64")
    symbols = function_ranges(binary)
    if name not in symbols:
        sys.exit(f"{binary}: missing function {name}")
    for block in frame_dump(binary).split("\n\n"):
        if covered(frame_ranges(block), *symbols[name]):
            return block
    sys.exit(f"{binary}: no FDE covering {name}")


def check_sve_edge(binary):
    cfi = function_cfi(binary, "sve_frame")
    if not re.search(r"DW_CFA_def_cfa_expression .*DW_OP_bregx: 46\b", cfi):
        sys.exit(f"{binary}: expected CFA to depend on VG in sve_frame")


def frame_columns_at(binary, pc):
    """Return the readelf frames-interp row at pc keyed by column name.

    readelf prints no table for an FDE without instructions; its rules are
    then the CIE's initial row.
    """
    cies = {}
    for block in output("readelf", "--debug-dump=frames-interp", binary).split("\n\n"):
        entry = re.search(r"^([0-9a-f]+) [0-9a-f]+ [0-9a-f]+ (?:CIE|FDE cie=([0-9a-f]+) pc=([0-9a-f]+)\.\.([0-9a-f]+))",
                          block, re.M)
        header = re.search(r"^\s+LOC\s+(.+)$", block, re.M)
        rows = [(int(m[1], 16), m[2].split()) for m in re.finditer(r"^([0-9a-f]+)\s+([^\n]+)$", block, re.M)
                if header and m.start() > header.start()]
        if not entry:
            continue
        if not entry[2]:
            cies[entry[1]] = dict(zip(header[1].split(), rows[0][1])) if header and rows else {}
            continue
        if not int(entry[3], 16) <= pc < int(entry[4], 16):
            continue
        if not header:
            return cies.get(entry[2], {})
        rules = next((r for addr, r in reversed(rows) if addr <= pc), [])
        return dict(zip(header[1].split(), rules))
    return {}


def check_sme_edge(binary):
    """sme_switch saves the streaming VG for sme_sve_frame, whose CFA uses it."""
    code = output("llvm-objdump", "-d", "--no-show-raw-insn", "--disassemble-symbols=sme_switch,sme_sve_frame",
                  binary)
    calls = {m[2]: int(m[1], 16) for m in re.finditer(r"^\s*([0-9a-f]+):\s+bl\s+0x[0-9a-f]+ <(\w+)>", code, re.M)}
    if "spin" not in calls or "sme_switch" not in calls:
        sys.exit(f"{binary}: expected sme_sve_frame > sme_switch > spin calls")
    # sme_sve_frame stays in streaming mode, allocates one vector (8 * VG
    # bytes) and describes it with sp + N + 8 * VG, N being the CFA offset
    # before the allocation.
    frame = re.search(r"<sme_sve_frame>:\n((?:.*\n)*?)\n", code + "\n")
    alloc = re.search(r"^\s*([0-9a-f]+):\s+addvl\s+sp, sp, #-0x1$", frame[1] if frame else "", re.M)
    cfi = function_cfi(binary, "sme_sve_frame")
    # Clang 23 and Clang 21 spell sp + N + 8 * VG differently.
    expr = re.search(r"DW_CFA_def_cfa_expression \((?:DW_OP_breg31 \(sp\): (\d+); DW_OP_bregx: 46 \(vg\) 0; "
                     r"DW_OP_lit8|DW_OP_breg31 \(sp\): 0; DW_OP_consts: (\d+); DW_OP_plus; DW_OP_consts: 8; "
                     r"DW_OP_bregx: 46 \(vg\) 0); DW_OP_mul; DW_OP_plus\)", cfi)
    before = frame_columns_at(binary, int(alloc[1], 16)).get("CFA") if alloc else None
    if not frame or "smst" in frame[1] or not expr or before != f"sp+{expr[1] or expr[2]}":
        sys.exit(f"{binary}: sme_sve_frame must stay streaming with CFA sp+N+8*VG after addvl #-1, "
                 f"got CFA {before} before the allocation")
    if frame_columns_at(binary, calls["sme_switch"]).get("CFA") != "exp":
        sys.exit(f"{binary}: sme_sve_frame at bl sme_switch must use the VG expression CFA")
    # sme_switch reads VG with cntd, stores it, and calls spin after smstop.
    save = re.search(r"cntd\s+(x\d+)\n(?:.*\n)*?\s*([0-9a-f]+):\s+str\s+\1, \[sp(?:, #(0x[0-9a-f]+))?\]\n"
                     r"(?:.*\n)*?.*smstop\s+sm\n.*bl\s+0x[0-9a-f]+ <spin>", code)
    if not save:
        sys.exit(f"{binary}: sme_switch must save VG before smstop and then call spin")
    # Where spin's caller is unwound (the call itself, return address - 4),
    # the CFI must give VG at the slot the store wrote, and the return
    # address in the frame. The CFA is sp+N at the store.
    at_store = re.fullmatch(r"sp\+(\d+)", frame_columns_at(binary, int(save[2], 16)).get("CFA", ""))
    slot = int(at_store[1]) - int(save[3] or "0", 16) if at_store else None
    cols = frame_columns_at(binary, calls["spin"])
    if (not slot or cols.get("vg") != f"c-{slot}" or not re.fullmatch(r"sp\+\d+", cols.get("CFA", ""))
            or not re.fullmatch(r"c-\d+", cols.get("ra", ""))):
        sys.exit(f"{binary}: sme_switch at bl spin must give vg at the saved slot c-{slot}, got {cols}")


def check_scs_edge(binary):
    for name in ("scs_clang", "scs_ra_only"):
        cfi = function_cfi(binary, name)
        x18 = r"DW_OP_breg18(?: \(x18\))?: -8\)"
        if not re.search(r"DW_CFA_val_expression: r18\b.*" + x18, cfi):
            sys.exit(f"{binary}: missing previous x18 rule in {name}")
        spill = "DW_CFA_offset: r30 " in cfi
        if name == "scs_clang":
            if not spill:
                sys.exit(f"{binary}: missing normal LR spill in {name}")
        elif spill or not re.search(r"DW_CFA_expression: r30\b.*" + x18, cfi):
            sys.exit(f"{binary}: LR must be saved only on the shadow stack in {name}")


def check_pac_bkey_edge(binary):
    frames = frame_dump(binary)
    if 'Augmentation:          "zRB"' not in frames:
        sys.exit(f"{binary}: missing B-key PAC augmentation zRB")
    bkey_cfi = function_cfi(binary, "pac_bkey_fn")
    if "DW_CFA_AARCH64_negate_ra_state" not in bkey_cfi:
        sys.exit(f"{binary}: missing DW_CFA_AARCH64_negate_ra_state in pac_bkey_fn")
    pc_cfi = function_cfi(binary, "pac_pc_fn")
    if "DW_CFA_AARCH64_negate_ra_state_with_pc" not in pc_cfi:
        sys.exit(f"{binary}: missing DW_CFA_AARCH64_negate_ra_state_with_pc in pac_pc_fn")


def check_aarch64_bigframe(binary):
    cfi = function_cfi(binary, "bigframe_outer")
    offs = [int(v) for v in re.findall(r"DW_CFA_def_cfa_offset:\s*(\d+)", cfi)]
    if not any(v >= 40960 for v in offs):
        sys.exit(f"{binary}: expected DW_CFA_def_cfa_offset >= 40960 in bigframe_outer, got {offs}")
    dis = output("llvm-objdump", "-d", "--disassemble-symbols=bigframe_outer", binary)
    m_call = re.search(r"^\s*([0-9a-f]+):\s+[0-9a-f]+\s+bl\s+0x[0-9a-f]+\s+<bigframe_leaf>", dis, re.M)
    if not m_call:
        sys.exit(f"{binary}: could not locate bl bigframe_leaf inside bigframe_outer")
    call_pc = int(m_call[1], 16)
    interp = output("readelf", "--debug-dump=frames-interp", binary)
    symbols = function_ranges(binary)
    lo, hi = symbols["bigframe_outer"]
    row = None
    for block in interp.split("\n\n"):
        if covered(frame_ranges(block), lo, hi):
            rows = [
                (int(m[1], 16), m[2].split())
                for m in re.finditer(r"^([0-9a-f]+)\s+([^\n]+)$", block, re.M)
            ]
            row = next((rules for addr, rules in reversed(rows) if addr <= call_pc), None)
            break
    cfa_m = re.fullmatch(r"sp\+(\d+)", row[0]) if row else None
    if not row or not cfa_m or int(cfa_m[1]) < 40960 or not any(re.fullmatch(r"c-\d+", tok) for tok in row[1:]):
        sys.exit(f"{binary}: bigframe_outer at bl {call_pc:#x} expected CFA >= sp+40960 and saved LR, got {row}")


def check_aarch64_sve_sig(binary):
    frames = frame_dump(binary)
    for fn in ("sve_sig_frame", "sve_sig_real_frame"):
        sve_cfi = function_cfi(binary, fn)
        if not re.search(r"DW_CFA_def_cfa_expression .*DW_OP_bregx: 46\b", sve_cfi):
            sys.exit(f"{binary}: expected VG-dependent CFA expression in {fn}")
    if "sve_real_handler" not in function_ranges(binary):
        sys.exit(f"{binary}: missing sve_real_handler symbol for real SIGUSR1 delivery")
    tramp_cfi = function_cfi(binary, "sve_sig_tramp")
    m_cie = re.search(r"FDE cie=([0-9a-f]+)", tramp_cfi)
    if not m_cie:
        sys.exit(f"{binary}: missing CIE reference for sve_sig_tramp")
    cie_off = m_cie[1]
    cie_block = re.search(rf"^{cie_off} [0-9a-f]+ 00000000 CIE\n(.*?)(?:\n\n|\Z)", frames, re.M | re.S)
    if not cie_block or not re.search(r'Augmentation:\s+"z[^"]*S[^"]*"', cie_block[1]):
        sys.exit(f"{binary}: expected signal-frame ('S') CIE augmentation on sve_sig_tramp")


def check_cfi_jump(binary):
    frames = frame_dump(binary)
    ranges = frame_ranges(frames)
    if len(ranges) < 2:
        sys.exit(f"{binary}: expected Clang CFI to emit multiple FDEs")
    functions = function_ranges(binary)
    if "go" not in functions:
        sys.exit(f"{binary}: missing the indirect-call function")
    if not covered(ranges, *functions["go"]):
        sys.exit(f"{binary}: go is not covered by an FDE")
    go = output("objdump", "-d", "--no-show-raw-insn", "--disassemble=go", str(binary))
    # The hot loop, then the type check: a compare, an indirect call or jump
    # through the pointer and a trap on mismatch.
    if not re.search(r"^\s*[0-9a-f]+:\s+j[a-z]+\s+[0-9a-f]+ <go\+0x[0-9a-f]+>$", go, re.M):
        sys.exit(f"{binary}: go has no loop")
    if not re.search(r"^\s*[0-9a-f]+:\s+(?:call|jmp)q?\s+\*%", go, re.M):
        sys.exit(f"{binary}: go has no indirect call or jump")
    if not re.search(r"^\s*[0-9a-f]+:\s+ud[12]\b", go, re.M):
        sys.exit(f"{binary}: go has no Clang CFI type check trap")
    main = output("objdump", "-d", "--no-show-raw-insn", "--disassemble=main", str(binary))
    if not re.search(r"^\s*[0-9a-f]+:\s+callq?\s+[0-9a-f]+ <go>$", main, re.M):
        sys.exit(f"{binary}: main does not call go")


def check_more_edges(directory):
    check_arm_exidx_hole(directory / "edge-armhf-exidx")
    check_arm_interwork(directory / "edge-armhf-interwork")
    check_arm_ehabi(directory / "edge-armhf-ehabi")
    check_x32_edge(directory / "edge-x32")
    check_gcs_edge(directory / "edge-aarch64-gcs")
    check_sve_edge(directory / "edge-aarch64-sve")
    check_scs_edge(directory / "edge-aarch64-scs")
    check_pac_bkey_edge(directory / "edge-aarch64-pac-bkey")
    check_aarch64_bigframe(directory / "edge-aarch64-bigframe")
    check_aarch64_sve_sig(directory / "edge-aarch64-sve-sig")
    check_sme_edge(directory / "edge-aarch64-sme")
    check_cfi_jump(directory / "cfi-jump")
    print(
        "armhf exidx hole/interworking/EHABI opcodes, x32, GCS, SVE, SVE+signal, SME, shadow call stack, "
        "PAC B-key/PC, AArch64 bigframe, and Clang CFI checks passed."
    )


def check_standalone_edges(directory):
    check_s390x_edge(directory / "edge-s390x")
    check_s390x_frames(directory / "edge-s390x-frames")
    check_loongarch_edge(directory / "edge-loongarch64")
    check_ppc64le_edge(directory / "edge-ppc64le")
    check_ppc64le_savegpr(directory / "edge-ppc64le-savegpr")
    print("s390x, s390x signal/packed-stack, loongarch64, ppc64le and ppc64le save/restore edge checks passed.")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory", type=Path, help="bin directory containing cross fixtures")
    ap.add_argument("arch", choices=(*ARCH_ELF, "edges", "more"), help="architecture to verify")
    args = ap.parse_args()

    if args.arch == "more":
        check_more_edges(args.directory)
        return

    if args.arch == "edges":
        check_standalone_edges(args.directory)
        return

    if args.arch == "m32":
        check_edge(args.directory, "m32")
        print("i386 edge fixture checks passed.")
        return

    variants = ["", "-fp", "-debugframe", "-debugframe-split", "-no-eh-frame-hdr"]
    if args.arch == "riscv64":
        variants.append("-nocfi")
    if args.arch == "armhf":
        variants += ["-exidx", "-fp-arm"]

    for variant in variants:
        stem = f"{args.arch}-O2{variant}"
        check_workload(
            args.directory / f"c-{stem}",
            args.arch,
            variant,
            ("spin", "shlib_cb", "scenario_shlib", "main"),
        )
        check_workload(
            args.directory / f"libwork-{stem}.so",
            args.arch,
            variant,
            ("lib_inner", "lib_outer"),
        )
    if args.arch in ("aarch64", "armhf", "riscv64"):
        check_edge(args.directory, args.arch)
        print(f"{args.arch} cross-compiled workload and edge fixture checks passed.")
    else:
        print(f"{args.arch} cross-compiled workload checks passed.")


if __name__ == "__main__":
    main()
