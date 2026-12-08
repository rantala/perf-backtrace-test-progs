# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check x86-64 workload properties without recording perf samples."""

import argparse
import re
import subprocess
import sys
import tempfile
from functools import cache
from pathlib import Path


def disassemble(binary, symbol):
    return subprocess.check_output(
        ["objdump", "-d", "--no-show-raw-insn", f"--disassemble={symbol}", binary],
        text=True,
    )


@cache
def frame_entries(binary):
    frames = subprocess.check_output(
        ["readelf", "--debug-dump=frames-interp", binary],
        text=True,
    )
    entries = []
    for block in frames.split("\n\n"):
        fde = re.search(r" FDE .* pc=([0-9a-f]+)\.\.([0-9a-f]+)", block)
        if fde:
            start, end = (int(value, 16) for value in fde.groups())
            rows = [
                (int(match[1], 16), match[2].split())
                for match in re.finditer(r"^([0-9a-f]+)\s+([^\n]+)$", block, re.M)
            ]
            entries.append((start, end, rows))
    return entries


def frame_row(binary, pc):
    for start, end, rows in frame_entries(binary):
        if start <= pc < end:
            return next((rules for addr, rules in reversed(rows) if addr <= pc), [])
    return []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bin", type=Path)
    args = parser.parse_args()
    errors = []

    def check(condition, message):
        if not condition:
            errors.append(message)

    for compiler in ("gcc", "clang"):
        workload = args.bin / f"c-{compiler}-O2"
        corner = args.bin / f"corner-{compiler}-O2"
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

    if errors:
        sys.exit("\n".join(errors))
    print("Workload recursion, stack sizes, CFI, and loader checks passed.")


if __name__ == "__main__":
    main()
