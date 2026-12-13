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
    ranges = {}
    for line in output("readelf", "-Ws", binary).splitlines():
        fields = line.split()
        if len(fields) >= 8 and fields[3] == "FUNC":
            start = int(fields[1], 16)
            size = int(fields[2], 0)
            name = fields[7].split("@", 1)[0]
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


def check_riscv_edge(binary, *, zcmp=False):
    headers = check_elf_header(binary, "riscv64")
    frames = frame_dump(binary)
    ranges = frame_ranges(frames)
    symbols = function_ranges(binary)
    # Only the wrapper should need fallback unwinding.
    for name in ("spin", "_start" if zcmp else "main"):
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

    if zcmp:
        code = nocfi("riscv_zcmp")
        if not code.startswith(b"\x52\xb8") or not code.endswith(b"\x52\xbe"):
            sys.exit(f"{binary}: expected cm.push/cm.popret with {{ra,s0}} and a 16-byte frame")
        return

    if "DW_CFA_def_cfa_expression" not in frames or "DW_CFA_remember_state" not in frames:
        sys.exit(f"{binary}: missing riscv_vec_epilogue CFI directives")
    nocfi("riscv_nocfi_fp")
    nocfi("riscv_sigreturn_tramp")
    if b"\x06\xe4\x82\x92" not in nocfi("riscv_c_jalr"):
        sys.exit(f"{binary}: expected c.sdsp ra,8(sp) followed by c.jalr t0")
    code = nocfi("riscv_save_restore")
    # The linker can relax auipc + jalr t0 to jal t0.
    first = int.from_bytes(code[:4], "little")
    second = int.from_bytes(code[4:8], "little")
    if first & 0xfff != 0x2ef and not (first & 0x7f == 0x17 and second & 0x7fff == 0x2e7):
        sys.exit(f"{binary}: missing save helper call via t0")
    for helper in ("save", "restore"):
        if not any(name.startswith(f"__riscv_{helper}_") for name in symbols):
            sys.exit(f"{binary}: missing __riscv_{helper}_ helper")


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
    elif arch == "m32":
        binary = directory / "edge-m32"
        check_elf_header(binary, arch)
        frames = output("readelf", "-wf", binary)
        symbols = function_ranges(binary)
        eh_ranges = frame_ranges(frames)
        for name in ("x86_ebp_below_sp", "x86_rt_sigreturn_tramp", "x86_sigreturn_tramp"):
            start, end = symbols[name]
            if any(lo < end and start < hi for lo, hi in eh_ranges):
                sys.exit(f"{binary}: unexpected CFI on {name}")
        syms_text = output("readelf", "-Ws", binary)
        for label in ("x86_rt_sigreturn_int80", "x86_sigreturn_mov", "x86_sigreturn_int80"):
            if label not in syms_text:
                sys.exit(f"{binary}: missing {label} symbol")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory", type=Path, help="bin directory containing cross fixtures")
    ap.add_argument("arch", choices=tuple(ARCH_ELF), help="architecture to verify")
    args = ap.parse_args()

    if args.arch == "m32":
        check_edge(args.directory, "m32")
        print("i386 edge fixture checks passed.")
        return

    variants = ["", "-fp", "-debugframe", "-debugframe-split", "-no-eh-frame-hdr"]
    if args.arch == "riscv64":
        variants.append("-nocfi")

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
