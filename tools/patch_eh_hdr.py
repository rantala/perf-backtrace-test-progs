#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Patch a binary's .eh_frame_hdr to omit the FDE search table (DW_EH_PE_omit)."""

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

DW_EH_PE_OMIT = 0xFF
PTR_ENC_SIZES = {
    0x00: 8,  # DW_EH_PE_absptr (64-bit ELF)
    0x02: 2,  # DW_EH_PE_udata2
    0x03: 4,  # DW_EH_PE_udata4
    0x04: 8,  # DW_EH_PE_udata8
    0x0A: 2,  # DW_EH_PE_sdata2
    0x0B: 4,  # DW_EH_PE_sdata4
    0x0C: 8,  # DW_EH_PE_sdata8
}


def find_eh_frame_hdr(readelf_sections):
    """Return (file_offset, size) for .eh_frame_hdr from `readelf -WS` output."""
    m = re.search(
        r"^\s*\[\s*\d+\]\s+\.eh_frame_hdr\s+\S+\s+[0-9a-fA-F]+\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)",
        readelf_sections,
        re.M,
    )
    if not m:
        raise ValueError("missing .eh_frame_hdr section")
    return int(m[1], 16), int(m[2], 16)


def ptr_size_for_encoding(data, ptr_enc):
    if ptr_enc == DW_EH_PE_OMIT:
        raise ValueError("eh_frame_ptr_enc is DW_EH_PE_omit")
    low = ptr_enc & 0x0F
    if low == 0x00:  # DW_EH_PE_absptr: 4 on ELFCLASS32, 8 on ELFCLASS64
        if len(data) >= 5 and data[:4] == b"\x7fELF":
            if data[4] == 1:
                return 4
            if data[4] == 2:
                return 8
            raise ValueError(f"unsupported ELF class {data[4]}")
        return 8
    size = PTR_ENC_SIZES.get(low)
    if size is None:
        raise ValueError(f"unsupported eh_frame_ptr_enc {ptr_enc:#x}")
    return size


def patch_bytes(data, offset, size):
    """Return a patched copy with fde_count_enc and table_enc set to DW_EH_PE_omit."""
    if size < 4 or offset + size > len(data):
        raise ValueError(f"invalid .eh_frame_hdr range {offset:#x}+{size:#x}")
    if data[offset] != 1:
        raise ValueError(f"unsupported .eh_frame_hdr version {data[offset]}")
    ptr_enc = data[offset + 1]
    ptr_size = ptr_size_for_encoding(data, ptr_enc)
    if size < 4 + ptr_size:
        raise ValueError(
            f"truncated .eh_frame_hdr: size {size} < {4 + ptr_size} for eh_frame_ptr_enc {ptr_enc:#x}"
        )
    out = bytearray(data)
    out[offset + 2] = DW_EH_PE_OMIT
    out[offset + 3] = DW_EH_PE_OMIT
    return bytes(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("binary", type=Path, help="ELF binary to patch in place")
    args = ap.parse_args()
    try:
        target = args.binary.resolve()
        secs = subprocess.check_output(["readelf", "-WS", target], text=True)
        offset, size = find_eh_frame_hdr(secs)
        st = target.stat()
        patched = patch_bytes(target.read_bytes(), offset, size)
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
    except (OSError, subprocess.CalledProcessError, ValueError) as err:
        sys.exit(f"{args.binary}: {err}")


if __name__ == "__main__":
    main()
