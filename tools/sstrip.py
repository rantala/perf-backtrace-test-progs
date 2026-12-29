#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Minimal ELF64 sstrip-like post-processor.

Removes the section header table and any trailing bytes past the end of the
program header segments, matching ELFkickers' sstrip:
- zeroes e_shoff, e_shnum, and e_shstrndx (leaving e_shentsize intact unless
  --zero-shentsize is passed)
- truncates the file at the end of the last segment
- with --zero-tail (-z), strips trailing NUL bytes and shrinks p_filesz of
  PT_LOAD segments that reach EOF
"""

import argparse
import json
import os
import re
import struct
import subprocess
import tempfile
from pathlib import Path

ELF_MAGIC = b"\x7fELF"
ELFCLASS64 = 2
ELFDATA2LSB = 1
PT_LOAD = 1

# Elf64_Ehdr fields:
#   e_shoff @ 40 (Q), e_ehsize @ 52 (H), e_phentsize @ 54 (H),
#   e_phnum @ 56 (H), e_shentsize @ 58 (H), e_shnum @ 60 (H),
#   e_shstrndx @ 62 (H), e_phoff @ 32 (Q)
PHDR_FMT = "<IIQQQQQQ"  # p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align


def sstrip_bytes(data: bytes, zero_tail: bool = False, zero_shentsize: bool = False) -> bytes:
    buf = bytearray(data)
    if len(buf) < 64 or buf[:4] != ELF_MAGIC:
        raise ValueError("not an ELF file")
    if buf[4] != ELFCLASS64 or buf[5] != ELFDATA2LSB:
        raise ValueError("only little-endian ELF64 is supported")

    e_phoff, _e_shoff = struct.unpack_from("<QQ", buf, 32)
    e_ehsize, e_phentsize, e_phnum = struct.unpack_from("<HHH", buf, 52)
    end = max(e_ehsize, e_phoff + e_phentsize * e_phnum)

    phdrs = []
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align = (
            struct.unpack_from(PHDR_FMT, buf, off)
        )
        phdrs.append((off, p_type, p_offset, p_filesz, p_memsz))
        if p_filesz:
            end = max(end, p_offset + p_filesz)

    new_end = min(end, len(buf))
    if zero_tail:
        min_end = max(e_ehsize, e_phoff + e_phentsize * e_phnum)
        # Do not trim into non-PT_LOAD segments (e.g. PT_DYNAMIC, PT_NOTE, PT_GNU_EH_FRAME).
        for _off, p_type, p_offset, p_filesz, _p_memsz in phdrs:
            if p_type != PT_LOAD and p_filesz:
                min_end = max(min_end, p_offset + p_filesz)
        while new_end > min_end and buf[new_end - 1] == 0:
            new_end -= 1
        for off, p_type, p_offset, p_filesz, _p_memsz in phdrs:
            if p_type == PT_LOAD and p_offset + p_filesz > new_end:
                new_filesz = max(0, new_end - p_offset)
                struct.pack_into("<Q", buf, off + 32, new_filesz)

    struct.pack_into("<Q", buf, 40, 0)  # e_shoff = 0
    if zero_shentsize:
        struct.pack_into("<H", buf, 58, 0)  # e_shentsize = 0
    struct.pack_into("<HH", buf, 60, 0, 0)  # e_shnum = 0, e_shstrndx = 0
    return bytes(buf[:new_end])


def extract_symmap(path, symbol_names):
    """Read GNU build ID and [lo, hi) text symbol ranges from an unstripped ET_EXEC ELF."""
    with open(path, "rb") as f:
        hdr = f.read(64)
    if len(hdr) < 64 or hdr[:4] != ELF_MAGIC or hdr[4] != ELFCLASS64 or hdr[5] != ELFDATA2LSB:
        raise ValueError(f"{path}: expected little-endian ELF64")
    e_type = struct.unpack_from("<H", hdr, 16)[0]
    if e_type != 2:
        raise ValueError(f"{path}: --write-symmap requires a non-PIE ET_EXEC binary (got e_type={e_type})")
    env = dict(os.environ, LC_ALL="C")
    notes = subprocess.check_output(["readelf", "-n", str(path)], env=env, text=True)
    m_bid = re.search(r"Build ID:\s+([0-9a-fA-F]+)", notes)
    if not m_bid:
        raise ValueError(f"{path}: missing GNU build ID")
    nm_out = subprocess.check_output(["nm", "-S", "--defined-only", str(path)], env=env, text=True)
    found = {}
    for line in nm_out.splitlines():
        parts = line.split()
        if len(parts) == 4:
            addr, size, kind, sym = parts
            if kind in ("t", "T", "w", "W"):
                found[sym] = (int(addr, 16), int(size, 16))
    symbols = {}
    for name in symbol_names:
        if name not in found:
            raise ValueError(f"{path}: symbol {name!r} not found")
        addr, size = found[name]
        if addr <= 0 or size <= 0:
            raise ValueError(f"{path}: symbol {name!r} has invalid range {addr:#x}+{size:#x}")
        symbols[name] = [addr, addr + size]
    return {
        "dso": Path(path).name,
        "build_id": m_bid[1].lower(),
        "symbols": symbols,
    }


def write_symmap(symmap_path, payload):
    dest = Path(symmap_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, indent=2, sort_keys=True)
            fp.write("\n")
        os.replace(tmp_name, dest)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-z", "--zero-tail", action="store_true", help="strip trailing NUL bytes")
    ap.add_argument("--zero-shentsize", action="store_true", help="also zero e_shentsize")
    ap.add_argument("--write-symmap", type=Path, help="save pre-strip build ID and symbol ranges JSON")
    ap.add_argument("--symbols", help="comma-separated symbol names for --write-symmap")
    ap.add_argument("files", nargs="+", help="ELF64 files to strip in place")
    args = ap.parse_args()

    symmap = None
    if args.write_symmap is not None:
        if len(args.files) != 1:
            ap.error("--write-symmap requires exactly one input file")
        names = [s.strip() for s in (args.symbols or "").split(",") if s.strip()]
        if not names:
            ap.error("--write-symmap requires non-empty --symbols")
        symmap = extract_symmap(args.files[0], names)

    for path in args.files:
        target = Path(path).resolve()
        st = target.stat()
        stripped = sstrip_bytes(target.read_bytes(), args.zero_tail, args.zero_shentsize)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(stripped)
            os.chmod(tmp_name, st.st_mode & 0o7777)
            os.replace(tmp_name, target)
        except BaseException:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    if symmap is not None:
        write_symmap(args.write_symmap, symmap)


if __name__ == "__main__":
    main()
