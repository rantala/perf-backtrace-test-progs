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
    print("i386 debug-frame and corner plugin checks passed.")


if __name__ == "__main__":
    main()
