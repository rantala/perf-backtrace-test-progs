# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import unittest

from patch_eh_hdr import DW_EH_PE_OMIT, find_eh_frame_hdr, patch_bytes

SAMPLE_SECTIONS = """\
Section Headers:
  [Nr] Name              Type            Address          Off    Size   ES Flg Lk Inf Al
  [17] .eh_frame_hdr     PROGBITS        0000000000002014 002014 00004c 00   A  0   0  4
"""


class PatchEhHdrTest(unittest.TestCase):
    def test_finds_and_patches_eh_frame_hdr(self):
        offset, size = find_eh_frame_hdr(SAMPLE_SECTIONS)
        self.assertEqual((offset, size), (0x2014, 0x4C))
        buf = b"\x00" * 8 + bytes([1, 0x1B, 0x03, 0x3B, 0x48, 0, 0, 0])
        patched = patch_bytes(buf, 8, 8)
        self.assertEqual(patched[8:12], bytes([1, 0x1B, DW_EH_PE_OMIT, DW_EH_PE_OMIT]))
        self.assertEqual(patched[12:], buf[12:])

    def test_rejects_missing_section_or_bad_version(self):
        with self.assertRaises(ValueError):
            find_eh_frame_hdr("  [ 1] .text PROGBITS 0000 0000 0010\n")
        with self.assertRaises(ValueError):
            patch_bytes(bytes([2, 0x1B, 0x03, 0x3B, 0, 0, 0, 0]), 0, 8)
        with self.assertRaises(ValueError):
            patch_bytes(bytes([1, 0x1B, 0x03, 0x3B]), 0, 4)
        # 8-byte absptr/udata8 pointer encoding requires 12 bytes total on ELF64, 8 bytes on ELF32.
        with self.assertRaises(ValueError):
            patch_bytes(bytes([1, 0x04, 0x03, 0x3B, 0, 0, 0, 0]), 0, 8)
        patched64 = patch_bytes(bytes([1, 0x04, 0x03, 0x3B]) + b"\x00" * 8, 0, 12)
        self.assertEqual(patched64[2:4], bytes([DW_EH_PE_OMIT, DW_EH_PE_OMIT]))
        elf32 = b"\x7fELF\x01" + b"\x00" * 3 + bytes([1, 0x00, 0x03, 0x3B, 0, 0, 0, 0])
        patched32 = patch_bytes(elf32, 8, 8)
        self.assertEqual(patched32[10:12], bytes([DW_EH_PE_OMIT, DW_EH_PE_OMIT]))


if __name__ == "__main__":
    unittest.main()
