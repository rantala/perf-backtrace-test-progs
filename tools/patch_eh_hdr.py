#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Patch a binary's .eh_frame_hdr search table.

omit:     set fde_count_enc and table_enc to DW_EH_PE_omit (no table)
unsorted: swap the last two table entries, breaking the sort order
short:    decrement fde_count, leaving the last FDE out of the table
long:     claim LONG_EXTRA entries past the end of the table
version:  set the header version to 2, which no consumer knows
pcrel:    re-encode the table entries as DW_EH_PE_pcrel | DW_EH_PE_sdata4
datarel:  re-encode eh_frame_ptr as DW_EH_PE_datarel | DW_EH_PE_sdata4
wide:     re-encode the table entries as DW_EH_PE_datarel | DW_EH_PE_sdata8
far:      fill the reserved 64-bit index in frame-lld-far from its FDEs
tombstone: replace the last table entry with mold's (i32::MAX, 0) tombstone

All modes change the last byte of the GNU build ID, so that perf's
build-ID cache cannot confuse a patched copy with the original binary.
"""

import argparse
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

DW_EH_PE_OMIT = 0xFF
DW_EH_PE_UDATA4 = 0x03
DW_EH_PE_PCREL_SDATA4 = 0x1B
DW_EH_PE_DATAREL_SDATA4 = 0x3B
DW_EH_PE_DATAREL_SDATA8 = 0x3C
MODES = ("omit", "unsorted", "short", "long", "version", "pcrel", "datarel", "wide", "far", "tombstone")
# Keep explicit historical XOR masks so older cached recordings cannot collide
# with a different variant when new modes are added.
BUILD_ID_MASKS = {
    "unsorted": 1,
    "short": 2,
    "long": 3,
    "version": 4,
    "pcrel": 5,
    "datarel": 6,
    "wide": 7,
    "far": 8,
    "omit": 9,
    "tombstone": 10,
}
LONG_EXTRA = 4
PTR_ENC_SIZES = {
    0x00: 8,  # DW_EH_PE_absptr (64-bit ELF)
    0x02: 2,  # DW_EH_PE_udata2
    0x03: 4,  # DW_EH_PE_udata4
    0x04: 8,  # DW_EH_PE_udata8
    0x0A: 2,  # DW_EH_PE_sdata2
    0x0B: 4,  # DW_EH_PE_sdata4
    0x0C: 8,  # DW_EH_PE_sdata8
}


def find_section(readelf_sections, name):
    """Return (file_offset, size) for section name from `readelf -WS` output, or None."""
    m = re.search(
        rf"^\s*\[\s*\d+\]\s+{re.escape(name)}\s+\S+\s+[0-9a-fA-F]+\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)",
        readelf_sections,
        re.M,
    )
    return (int(m[1], 16), int(m[2], 16)) if m else None


def retag_build_id(data, offset, size, mode):
    """Return data with the last build ID byte of the note at offset XORed with the mode's mask."""
    mask = BUILD_ID_MASKS.get(mode)
    if mask is None:
        raise ValueError(f"unknown mode {mode}")
    if size < 16 or offset + size > len(data):
        raise ValueError(f"invalid .note.gnu.build-id range {offset:#x}+{size:#x}")
    namesz, descsz, ntype = (int.from_bytes(data[offset + i : offset + i + 4], "little") for i in (0, 4, 8))
    desc = offset + 12 + (namesz + 3) // 4 * 4
    if ntype != 3 or data[offset + 12 : offset + 12 + namesz] != b"GNU\x00" or descsz == 0 or desc + descsz > offset + size:
        raise ValueError("malformed GNU build ID note")
    out = bytearray(data)
    out[desc + descsz - 1] ^= mask
    return bytes(out)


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


def patch_bytes(data, offset, size, mode="omit"):
    """Return a copy of data with the .eh_frame_hdr at offset patched for mode."""
    if mode == "far":
        raise ValueError("far requires the relocated FDEs")
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode}")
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
    if mode == "omit":
        out[offset + 2] = DW_EH_PE_OMIT
        out[offset + 3] = DW_EH_PE_OMIT
        return bytes(out)
    if mode == "version":
        out[offset] = 2
        return bytes(out)
    if mode == "datarel":
        # pcrel is relative to the field at offset 4, datarel to the header.
        if ptr_enc != DW_EH_PE_PCREL_SDATA4:
            raise ValueError(f"datarel needs a pcrel sdata4 eh_frame_ptr, got {ptr_enc:#x}")
        value = int.from_bytes(data[offset + 4 : offset + 8], "little", signed=True) + 4
        out[offset + 1] = DW_EH_PE_DATAREL_SDATA4
        out[offset + 4 : offset + 8] = value.to_bytes(4, "little", signed=True)
        return bytes(out)

    count_enc, table_enc = data[offset + 2], data[offset + 3]
    if count_enc != DW_EH_PE_UDATA4 or table_enc != DW_EH_PE_DATAREL_SDATA4:
        raise ValueError(
            f"{mode} needs udata4 fde_count and datarel sdata4 table, got {count_enc:#x}/{table_enc:#x}"
        )
    count_off = offset + 4 + ptr_size
    table_off = count_off + 4
    count = int.from_bytes(data[count_off:table_off], "little")
    if count < 2 or table_off + 8 * count > offset + size:
        raise ValueError(f"invalid fde_count {count} for .eh_frame_hdr size {size}")
    if mode == "unsorted":
        last = table_off + 8 * (count - 1)
        out[last - 8 : last], out[last : last + 8] = data[last : last + 8], data[last - 8 : last]
    elif mode == "pcrel":
        out[offset + 3] = DW_EH_PE_PCREL_SDATA4
        for pos in range(table_off, table_off + 8 * count, 4):
            value = int.from_bytes(data[pos : pos + 4], "little", signed=True) - (pos - offset)
            out[pos : pos + 4] = value.to_bytes(4, "little", signed=True)
    elif mode == "wide":
        if table_off + 16 * count > offset + size:
            raise ValueError(
                f"wide needs room for {count} 16-byte entries, got {offset + size - table_off} bytes"
            )
        values = [
            int.from_bytes(data[pos : pos + 4], "little", signed=True)
            for pos in range(table_off, table_off + 8 * count, 4)
        ]
        out[offset + 3] = DW_EH_PE_DATAREL_SDATA8
        for idx, value in enumerate(values):
            pos = table_off + 8 * idx
            out[pos : pos + 8] = value.to_bytes(8, "little", signed=True)
    elif mode == "tombstone":
        last = table_off + 8 * (count - 1)
        out[last : last + 4] = (0x7FFF_FFFF).to_bytes(4, "little", signed=True)
        out[last + 4 : last + 8] = (0).to_bytes(4, "little", signed=True)
    else:
        count += -1 if mode == "short" else LONG_EXTRA
        out[count_off:table_off] = count.to_bytes(4, "little")
    return bytes(out)


def far_header(sections, frames):
    """Build frame-lld-far's index from the relocated .eh_frame records."""
    addresses = dict(re.findall(
        r"^\s*\[\s*\d+\]\s+(\.eh_frame(?:_hdr)?)\s+PROGBITS\s+([0-9a-f]+)", sections, re.M
    ))
    if len(addresses) != 2:
        raise ValueError("missing frame sections")
    base = int(addresses[".eh_frame_hdr"], 16)
    delta = int(addresses[".eh_frame"], 16) - base
    entries = sorted(
        (int(pc, 16) - base, delta + int(off, 16))
        for off, pc in re.findall(
            r"^([0-9a-f]+) \w+ \w+ FDE cie=\w+ pc=([0-9a-f]+)", frames, re.M
        )
    )
    if len(entries) != 3:
        raise ValueError(f"expected three FDEs, got {len(entries)}")
    # eh_frame_ptr is relative to its field, the pairs to the header.
    header = struct.pack(
        "<BBBBqI", 1, 0x1C, DW_EH_PE_UDATA4, DW_EH_PE_DATAREL_SDATA8, delta - 4, len(entries)
    )
    return header + b"".join(struct.pack("<qq", *entry) for entry in entries)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=MODES, default="omit")
    ap.add_argument("binary", type=Path, help="ELF binary to patch in place")
    args = ap.parse_args()
    try:
        target = args.binary.resolve()
        secs = subprocess.check_output(["readelf", "-WS", target], text=True)
        offset, size = find_eh_frame_hdr(secs)
        st = target.stat()
        data = target.read_bytes()
        if args.mode == "far":
            frames = subprocess.check_output(["llvm-dwarfdump", "--eh-frame", target], text=True)
            header = far_header(secs, frames)
            if size != len(header) or data[offset:offset + size] != bytes(size):
                raise ValueError("far needs an empty 64-byte .eh_frame_hdr")
            patched = data[:offset] + header + data[offset + size:]
        else:
            patched = patch_bytes(data, offset, size, args.mode)
        note = find_section(secs, ".note.gnu.build-id")
        if not note:
            raise ValueError("no .note.gnu.build-id to retag")
        patched = retag_build_id(patched, *note, args.mode)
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
