#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Re-encode one .eh_frame FDE from pcrel|sdata4 (0x1b) to pcrel|sleb128 (0x19)."""

import argparse
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

DW_EH_PE_PCREL_SLEB128 = 0x19
DW_EH_PE_PCREL_SDATA4 = 0x1B


def encode_sleb128(value):
    """Encode signed integer value as minimal SLEB128 bytes."""
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if (value == 0 and (byte & 0x40) == 0) or (value == -1 and (byte & 0x40) != 0):
            out.append(byte)
            return bytes(out)
        out.append(byte | 0x80)


def decode_leb128(data, pos, signed=False):
    """Decode ULEB128 or SLEB128 starting at pos, returning (value, next_pos)."""
    value = 0
    shift = 0
    while True:
        if pos >= len(data):
            raise ValueError("truncated LEB128")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if (byte & 0x80) == 0:
            break
    if signed and (byte & 0x40):
        value -= 1 << shift
    return value, pos


def cie_fde_enc_offset(eh, cie_pos):
    """Return offset within eh of the R encoding byte in a v1 'zR' CIE, else None."""
    length = struct.unpack_from("<I", eh, cie_pos)[0]
    if length == 0 or length == 0xFFFFFFFF:
        return None
    end = cie_pos + 4 + length
    if end > len(eh) or struct.unpack_from("<I", eh, cie_pos + 4)[0] != 0:
        return None
    pos = cie_pos + 8
    if pos >= end or eh[pos] != 1:
        return None
    pos += 1
    try:
        aug_end = eh.index(0, pos, end)
    except ValueError:
        return None
    if bytes(eh[pos:aug_end]) != b"zR":
        return None
    pos = aug_end + 1
    _, pos = decode_leb128(eh, pos, signed=False)  # code_alignment_factor
    _, pos = decode_leb128(eh, pos, signed=True)   # data_alignment_factor
    if pos >= end:
        return None
    pos += 1                                        # return_address_register
    if pos >= end:
        return None
    aug_len, pos = decode_leb128(eh, pos, signed=False)
    if aug_len < 1 or pos + aug_len > end:
        return None
    return pos


def parse_eh_entries(eh):
    """Return (cies, fdes) where fdes list (fde_pos, cie_pos, loc_off, end)."""
    cies = set()
    fdes = []
    pos = 0
    while pos + 8 <= len(eh):
        length = struct.unpack_from("<I", eh, pos)[0]
        if length == 0:
            break
        if length == 0xFFFFFFFF:
            raise ValueError("64-bit .eh_frame entries are unsupported")
        body = pos + 4
        end = body + length
        if end > len(eh):
            raise ValueError(f"truncated .eh_frame entry at {pos:#x}")
        cie_id = struct.unpack_from("<I", eh, body)[0]
        if cie_id == 0:
            cies.add(pos)
        else:
            cie_pos = body - cie_id
            fdes.append((pos, cie_pos, body + 4, end))
        pos = end
    return cies, fdes


def patch_eh_frame_bytes(eh_bytes, eh_va, target_va, target_size):
    """Return eh_bytes with the target FDE/CIE patched from 0x1b to negative 0x19."""
    eh = bytearray(eh_bytes)
    cies, fdes = parse_eh_entries(eh)
    ref_counts = {}
    for _, cie_pos, _, _ in fdes:
        ref_counts[cie_pos] = ref_counts.get(cie_pos, 0) + 1

    matches = []
    for fde_pos, cie_pos, loc_off, end in fdes:
        if cie_pos not in cies:
            continue
        enc_off = cie_fde_enc_offset(eh, cie_pos)
        if enc_off is None or eh[enc_off] != DW_EH_PE_PCREL_SDATA4:
            continue
        if loc_off + 8 > end:
            continue
        rel = struct.unpack_from("<i", eh, loc_off)[0]
        rng = struct.unpack_from("<I", eh, loc_off + 4)[0]
        if eh_va + loc_off + rel == target_va and rng == target_size:
            matches.append((fde_pos, cie_pos, enc_off, loc_off, end))

    if len(matches) != 1:
        raise ValueError(
            f"expected 1 matching sdata4 FDE for {target_va:#x}+{target_size:#x}, found {len(matches)}"
        )
    fde_pos, cie_pos, enc_off, loc_off, end = matches[0]
    if ref_counts[cie_pos] != 1:
        raise ValueError(
            f"target CIE at {cie_pos:#x} is shared by {ref_counts[cie_pos]} FDEs"
        )
    delta = target_va - (eh_va + loc_off)
    if delta >= 0:
        raise ValueError(f"expected negative PC-relative delta, got {delta}")
    new_hdr = encode_sleb128(delta) + encode_sleb128(target_size)
    if len(new_hdr) > 8:
        raise ValueError(f"SLEB128 header ({len(new_hdr)} bytes) exceeds 8-byte sdata4 slot")
    rest = bytes(eh[loc_off + 8 : end])
    pad = b"\x00" * (8 - len(new_hdr))
    eh[enc_off] = DW_EH_PE_PCREL_SLEB128
    eh[loc_off:end] = new_hdr + rest + pad
    if len(eh) != len(eh_bytes):
        raise ValueError("internal error: .eh_frame size changed")
    return bytes(eh)


def find_section(readelf_sections, name):
    """Return (va, file_offset, size) for section name from `readelf -WS` output, or None."""
    match = re.search(
        rf"^\s*\[\s*\d+\]\s+{re.escape(name)}\s+\S+\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)",
        readelf_sections,
        re.M,
    )
    return tuple(int(v, 16) for v in match.groups()) if match else None


def retag_build_id(data, offset, size, xor_byte=DW_EH_PE_PCREL_SLEB128):
    """Return data with the last byte of the GNU build-ID note XORed with xor_byte."""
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
    out[desc + descsz - 1] ^= xor_byte
    return bytes(out)


def find_eh_frame(binary):
    secs = subprocess.check_output(["readelf", "-WS", binary], text=True)
    found = find_section(secs, ".eh_frame")
    if not found:
        raise ValueError(f"{binary}: missing .eh_frame section")
    return found


def find_symbol(binary, symbol):
    out = subprocess.check_output(["nm", "-S", "--defined-only", binary], text=True)
    match = re.search(rf"^([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+[tT]\s+{re.escape(symbol)}$", out, re.M)
    if not match:
        raise ValueError(f"{binary}: symbol {symbol!r} not found")
    return int(match[1], 16), int(match[2], 16)


def patch_binary(binary, symbol):
    path = Path(binary)
    secs = subprocess.check_output(["readelf", "-WS", path], text=True)
    eh_sec = find_section(secs, ".eh_frame")
    if not eh_sec:
        raise ValueError(f"{path}: missing .eh_frame section")
    bid_sec = find_section(secs, ".note.gnu.build-id")
    if not bid_sec:
        raise ValueError(f"{path}: missing .note.gnu.build-id section")
    eh_va, eh_off, eh_size = eh_sec
    _, bid_off, bid_size = bid_sec
    target_va, target_size = find_symbol(path, symbol)
    data = bytearray(path.read_bytes())
    patched = patch_eh_frame_bytes(data[eh_off : eh_off + eh_size], eh_va, target_va, target_size)
    data[eh_off : eh_off + eh_size] = patched
    data = retag_build_id(bytes(data), bid_off, bid_size)
    mode = path.stat().st_mode
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as tmp:
            tmp.write(data)
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("symbol")
    args = parser.parse_args()
    try:
        patch_binary(args.binary, args.symbol)
    except (OSError, ValueError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))


if __name__ == "__main__":
    main()
