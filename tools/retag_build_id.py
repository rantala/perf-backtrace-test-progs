#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""XOR the last byte of an ELF binary's .note.gnu.build-id in place."""

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


def find_section(readelf_sections, name):
    """Return (file_offset, size) for section name from `readelf -WS` output, or None."""
    match = re.search(
        rf"^\s*\[\s*\d+\]\s+{re.escape(name)}\s+\S+\s+[0-9a-fA-F]+\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)",
        readelf_sections,
        re.M,
    )
    return (int(match[1], 16), int(match[2], 16)) if match else None


def retag_note_bytes(data, offset, size, mask):
    """Return data with the last byte of the GNU build-ID note at offset XORed with mask."""
    if not 1 <= mask <= 255:
        raise ValueError(f"XOR mask must be in 1..255, got {mask}")
    if size < 16 or offset + size > len(data):
        raise ValueError(f"invalid .note.gnu.build-id range {offset:#x}+{size:#x}")
    namesz, descsz, ntype = (
        int.from_bytes(data[offset + i : offset + i + 4], "little") for i in (0, 4, 8)
    )
    desc = offset + 12 + (namesz + 3) // 4 * 4
    if (
        ntype != 3
        or data[offset + 12 : offset + 12 + namesz] != b"GNU\x00"
        or descsz == 0
        or desc + descsz > offset + size
    ):
        raise ValueError("malformed GNU build ID note")
    out = bytearray(data)
    out[desc + descsz - 1] ^= mask
    return bytes(out)


def parse_mask(value):
    mask = int(value, 0)
    if not 1 <= mask <= 255:
        raise argparse.ArgumentTypeError("XOR mask must be in 1..255")
    return mask


def retag_file(path, mask):
    target = Path(path).resolve()
    env = dict(os.environ, LC_ALL="C")
    secs = subprocess.check_output(["readelf", "-WS", target], env=env, text=True)
    note = find_section(secs, ".note.gnu.build-id")
    if not note:
        raise ValueError(f"{path}: missing .note.gnu.build-id section")
    st = target.stat()
    patched = retag_note_bytes(target.read_bytes(), *note, mask)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(patched)
        os.chmod(tmp_name, st.st_mode & 0o7777)
        os.replace(tmp_name, target)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--xor", required=True, type=parse_mask, help="XOR mask (1..255, decimal or 0x hex)")
    ap.add_argument("binary", type=Path, help="ELF binary to retag in place")
    args = ap.parse_args(argv)
    try:
        retag_file(args.binary, args.xor)
    except (OSError, subprocess.CalledProcessError, ValueError) as err:
        sys.exit(str(err))
    return 0


if __name__ == "__main__":
    sys.exit(main())
