# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check BOLT function order and rewritten unwind coverage."""

import re
import subprocess
import sys
from pathlib import Path

from check_cross import covered, frame_dump, frame_ranges, function_ranges, output


def check_layout(binary, headers, symbols, fdes, names, *, split=False):
    sections = {
        name: (int(addr, 16), int(addr, 16) + int(size, 16))
        for name, addr, size in re.findall(
            r"\]\s+(\.\S+)\s+PROGBITS\s+(\w+)\s+\w+\s+(\w+)", headers
        )
    }
    if ".bolt.org.text" not in sections or ".note.bolt_info" not in headers:
        sys.exit(f"{binary}: missing BOLT sections")
    if ".text" not in sections:
        sys.exit(f"{binary}: missing .text section")

    def check_function(name, ranges):
        if name not in symbols or not covered(ranges, *symbols[name]):
            sys.exit(f"{binary}: missing or misplaced {name}")
        if not covered(fdes, *symbols[name]):
            sys.exit(f"{binary}: no rewritten FDE covering {name}")

    for name in names:
        check_function(name, [sections[".text"]])
    if not split:
        return
    addresses = [symbols[name][0] for name in names]
    if addresses != sorted(set(addresses)):
        sys.exit(f"{binary}: unexpected function order for {names}")
    # Check the workload's hot loop, not an unrelated fragment from startup code.
    cold = [span for name, span in sections.items() if name.startswith(".text.cold")]
    fragments = [name for name in symbols if name.startswith("spin.cold.")]
    if not fragments:
        sys.exit(f"{binary}: expected BOLT to split spin")
    for fragment in fragments:
        check_function(fragment, cold)


def main(directory):
    exe = directory / "c-gcc-O2-bolt"
    dso = directory / "libwork-gcc-O2-bolt.so"
    for path, names in (
        (exe, ("spin", "shlib_cb", "scenario_shlib", "main")),
        (dso, ("lib_inner", "lib_outer")),
    ):
        check_layout(
            path, output("readelf", "-WS", path), function_ranges(path),
            frame_ranges(frame_dump(path)), names, split=path == exe,
        )
    subprocess.run([exe, "1", "c_shlib"], check=True)
    subprocess.run([exe, "1"], check=True)
    print("BOLT layout, split-function CFI and execution checks passed.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
