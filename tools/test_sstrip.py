# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sstrip import (
    ELFCLASS64,
    ELFDATA2LSB,
    ELF_MAGIC,
    PHDR_FMT,
    PT_LOAD,
    extract_symmap,
    main,
    sstrip_bytes,
)


def make_elf64(seg_data: bytes, trailing: bytes = b"SECTION_HEADERS", *, e_type: int = 2) -> bytes:
    ehdr = bytearray(64)
    ehdr[0:4] = ELF_MAGIC
    ehdr[4] = ELFCLASS64
    ehdr[5] = ELFDATA2LSB
    ehdr[6] = 1
    struct.pack_into("<H", ehdr, 16, e_type)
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

    def test_extract_symmap_requires_et_exec_and_text_symbols(self):
        bid = "aa" * 20
        with tempfile.TemporaryDirectory() as tmp:
            pie = Path(tmp) / "pie"
            pie.write_bytes(make_elf64(b"\x90\xc3", e_type=3))
            with self.assertRaisesRegex(ValueError, "ET_EXEC"):
                extract_symmap(pie, ["main"])

            exe = Path(tmp) / "exe"
            exe.write_bytes(make_elf64(b"\x90\xc3", e_type=2))
            nm_out = (
                "0000000000401000 0000000000000020 T main\n"
                "0000000000404000 0000000000000004 D leaf\n"
                "0000000000404010 0000000000000004 B bss_sym\n"
            )
            with patch(
                "sstrip.subprocess.check_output",
                side_effect=[f"    Build ID: {bid}\n", nm_out],
            ):
                self.assertEqual(
                    extract_symmap(exe, ["main"]),
                    {"dso": "exe", "build_id": bid, "symbols": {"main": [0x401000, 0x401020]}},
                )
            for data_sym in ("leaf", "bss_sym"):
                with (
                    self.subTest(sym=data_sym),
                    patch(
                        "sstrip.subprocess.check_output",
                        side_effect=[f"    Build ID: {bid}\n", nm_out],
                    ),
                    self.assertRaisesRegex(ValueError, "not found"),
                ):
                    extract_symmap(exe, [data_sym])

    def test_main_strips_atomically_and_preserves_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "prog"
            exe.write_bytes(make_elf64(b"\x90\xc3\x00\x00"))
            exe.chmod(0o751)
            with patch.object(sys, "argv", ["sstrip.py", "-z", str(exe)]):
                main()
            self.assertEqual(exe.stat().st_mode & 0o777, 0o751)
            self.assertEqual(len(exe.read_bytes()), 64 + 56 + 2)
            self.assertEqual(list(Path(tmp).iterdir()), [exe])


if __name__ == "__main__":
    unittest.main()
