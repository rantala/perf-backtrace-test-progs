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
import struct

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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-z", "--zero-tail", action="store_true", help="strip trailing NUL bytes")
    ap.add_argument("--zero-shentsize", action="store_true", help="also zero e_shentsize")
    ap.add_argument("files", nargs="+", help="ELF64 files to strip in place")
    args = ap.parse_args()

    for path in args.files:
        with open(path, "rb") as f:
            stripped = sstrip_bytes(f.read(), args.zero_tail, args.zero_shentsize)
        with open(path, "wb") as f:
            f.write(stripped)


if __name__ == "__main__":
    main()
