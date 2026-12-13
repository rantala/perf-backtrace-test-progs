# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check x86-64 workload properties without recording perf samples."""

import argparse
import os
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


def row_at(rows, pc):
    return next((rules for addr, rules in reversed(rows) if addr <= pc), [])


def frame_row(binary, pc):
    for start, end, rows in frame_entries(binary):
        if start <= pc < end:
            return row_at(rows, pc)
    return []


def function_ranges(binary):
    symbols = subprocess.check_output(["nm", "-S", "--defined-only", binary], text=True)
    return {
        name: (int(start, 16), int(start, 16) + int(size, 16))
        for start, size, name in re.findall(r"^(\w+) (\w+) [tT] (\S+)$", symbols, re.M)
    }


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


def check_nested(binary, check, *, control):
    symbols = function_ranges(binary)
    start, _ = symbols["bridge"]
    prefix, prefix_end = symbols["fde_prefix"]
    inner, inner_end = symbols["fde_inner"]
    tail, tail_end = symbols["fde_tail"]
    entries = []
    for lo, hi, rows in frame_entries(binary):
        if lo >= tail_end or hi <= start:
            continue
        entries.append((lo, hi))
        # Check each covering FDE independently where their ranges overlap.
        for pc in (prefix, inner, tail):
            if lo <= pc < hi:
                row = row_at(rows, pc)
                check(row == ["rsp+48", "c-8"],
                      f"{binary}: unexpected rules at {pc:#x} in FDE starting at {lo:#x}: {row}")
    entries.sort()
    unwind = subprocess.check_output(["llvm-readelf", "--unwind", binary], text=True)
    locations = re.findall(r"initial_location: (0x\w+)\s+address:", unwind)
    indexed = [int(pc, 16) for pc in locations if start <= int(pc, 16) < tail_end]
    check(
        start < prefix < prefix_end == inner < inner_end == tail < tail_end
        and entries and entries[0][0] == start and entries[0][1] >= tail_end
        and entries[1:] == ([] if control else [(inner, tail)])
        and indexed == ([start] if control else [start, inner]),
        f"{binary}: unexpected FDE ranges {entries} or index {indexed}",
    )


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

    check_overlap(args.bin / "fde-overlap", check)
    check_nested(args.bin / "fde-nested", check, control=False)
    check_nested(args.bin / "fde-nested-control", check, control=True)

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

    if errors:
        sys.exit("\n".join(errors))
    print("Workload call, stack, CFI, and loader checks passed.")


if __name__ == "__main__":
    main()
