# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
import struct
import unittest

from sstrip import ELFCLASS64, ELFDATA2LSB, ELF_MAGIC, PHDR_FMT, PT_LOAD, sstrip_bytes


def make_elf64(seg_data: bytes, trailing: bytes = b"SECTION_HEADERS") -> bytes:
    ehdr = bytearray(64)
    ehdr[0:4] = ELF_MAGIC
    ehdr[4] = ELFCLASS64
    ehdr[5] = ELFDATA2LSB
    ehdr[6] = 1
    e_phoff = 64
    e_shoff = 64 + 56 + len(seg_data)
    struct.pack_into("<QQ", ehdr, 32, e_phoff, e_shoff)
    struct.pack_into("<HHHHHH", ehdr, 52, 64, 56, 1, 64, 3, 2)
    phdr = struct.pack(PHDR_FMT, PT_LOAD, 5, 120, 0x400000, 0x400000, len(seg_data), len(seg_data) + 16, 0x1000)
    return bytes(ehdr) + phdr + seg_data + trailing


class SstripTest(unittest.TestCase):
    def test_strips_section_headers_and_keeps_shentsize(self):
        raw = make_elf64(b"\x90\x90\x00\x00")
        out = sstrip_bytes(raw)
        self.assertEqual(len(out), 64 + 56 + 4)
        e_shoff = struct.unpack_from("<Q", out, 40)[0]
        e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", out, 58)
        self.assertEqual((e_shoff, e_shentsize, e_shnum, e_shstrndx), (0, 64, 0, 0))

    def test_zero_tail_shrinks_pt_load_filesz(self):
        raw = make_elf64(b"\x90\xc3\x00\x00\x00\x00")
        out = sstrip_bytes(raw, zero_tail=True)
        self.assertEqual(len(out), 64 + 56 + 2)
        p_filesz = struct.unpack_from("<Q", out, 64 + 32)[0]
        self.assertEqual(p_filesz, 2)


if __name__ == "__main__":
    unittest.main()
