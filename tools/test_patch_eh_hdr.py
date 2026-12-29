# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import struct
import unittest

from patch_eh_hdr import DW_EH_PE_OMIT, LONG_EXTRA, MODES, far_header, find_eh_frame_hdr, patch_bytes, retag_build_id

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

    def test_table_modes(self):
        entries = [(0x10, 0x100), (0x20, 0x200), (0x30, 0x300)]
        table = b"".join(
            loc.to_bytes(4, "little") + fde.to_bytes(4, "little") for loc, fde in entries
        )
        hdr = bytes([1, 0x1B, 0x03, 0x3B]) + (0x40).to_bytes(4, "little") + (3).to_bytes(4, "little") + table
        size = len(hdr)

        unsorted = patch_bytes(hdr, 0, size, "unsorted")
        self.assertEqual(unsorted[:20], hdr[:20])
        self.assertEqual(unsorted[20:28], hdr[28:36])
        self.assertEqual(unsorted[28:36], hdr[20:28])

        short = patch_bytes(hdr, 0, size, "short")
        self.assertEqual(int.from_bytes(short[8:12], "little"), 2)
        self.assertEqual(short[12:], table)

        long = patch_bytes(hdr, 0, size, "long")
        self.assertEqual(int.from_bytes(long[8:12], "little"), 3 + LONG_EXTRA)
        self.assertEqual(long[12:], table)

        tombstone = patch_bytes(hdr, 0, size, "tombstone")
        self.assertEqual(int.from_bytes(tombstone[8:12], "little"), 3)
        self.assertEqual(tombstone[12:28], table[:16])
        self.assertEqual(int.from_bytes(tombstone[28:32], "little", signed=True), 0x7FFF_FFFF)
        self.assertEqual(int.from_bytes(tombstone[32:36], "little", signed=True), 0)

    def test_header_encoding_modes(self):
        entries = [(0x10, 0x100), (0x20, 0x200)]
        table = b"".join(
            loc.to_bytes(4, "little") + fde.to_bytes(4, "little") for loc, fde in entries
        )
        hdr = bytes([1, 0x1B, 0x03, 0x3B]) + (0x40).to_bytes(4, "little") + (2).to_bytes(4, "little") + table

        version = patch_bytes(hdr, 0, len(hdr), "version")
        self.assertEqual(version, bytes([2]) + hdr[1:])

        # Each entry is now relative to its own field: field offsets 12, 16, 20, 24.
        pcrel = patch_bytes(hdr, 0, len(hdr), "pcrel")
        self.assertEqual(pcrel[:3], hdr[:3])
        self.assertEqual(pcrel[3], 0x1B)
        self.assertEqual(pcrel[4:12], hdr[4:12])
        decoded = [
            pos + int.from_bytes(pcrel[pos : pos + 4], "little", signed=True) for pos in range(12, 28, 4)
        ]
        self.assertEqual(decoded, [0x10, 0x100, 0x20, 0x200])

        # eh_frame_ptr pcrel at offset 4 becomes header-relative.
        datarel = patch_bytes(hdr, 0, len(hdr), "datarel")
        self.assertEqual(datarel[1], 0x3B)
        self.assertEqual(int.from_bytes(datarel[4:8], "little", signed=True), 0x44)
        self.assertEqual(datarel[8:], hdr[8:])
        with self.assertRaises(ValueError):
            patch_bytes(bytes([1, 0x03]) + hdr[2:], 0, len(hdr), "datarel")

    def test_far_header_sorts_full_width_pcs_and_keeps_fde_offsets(self):
        sections = SAMPLE_SECTIONS + "  [18] .eh_frame PROGBITS 0000000000002058 002058 000084 00 A 0 0 8\n"
        frames = """\
00000018 0000001c 0000001c FDE cie=00000000 pc=100401010...100401020
00000038 00000024 0000003c FDE cie=00000000 pc=100401000...100401010
00000060 0000001c 00000064 FDE cie=00000000 pc=100401020...100401030
"""
        first = 0x100401000 - 0x2014
        self.assertEqual(
            struct.unpack("<4sqI6q", far_header(sections, frames)),
            (bytes([1, 0x1C, 3, 0x3C]), 0x40, 3, first, 0x7C,
             first + 0x10, 0x5C, first + 0x20, 0xA4),
        )
        with self.assertRaises(ValueError):
            far_header(sections, frames.splitlines()[0])

    def test_wide_mode_sign_extends_table_entries(self):
        entries = [(0x10, 0x100), (-0x20, -0x200)]
        table = b"".join(
            loc.to_bytes(4, "little", signed=True) + fde.to_bytes(4, "little", signed=True)
            for loc, fde in entries
        )
        prefix = bytes([1, 0x1B, 0x03, 0x3B]) + (0x40).to_bytes(4, "little") + (2).to_bytes(4, "little")
        padded = prefix + table + bytes(16)
        wide = patch_bytes(padded, 0, len(padded), "wide")
        self.assertEqual(wide[:3], prefix[:3])
        self.assertEqual(wide[3], 0x3C)
        self.assertEqual(wide[4:12], prefix[4:12])
        decoded = [
            int.from_bytes(wide[pos : pos + 8], "little", signed=True)
            for pos in range(12, 44, 8)
        ]
        self.assertEqual(decoded, [0x10, 0x100, -0x20, -0x200])
        # Unpadded table has no room for 16-byte entries.
        unpadded = prefix + table
        with self.assertRaises(ValueError):
            patch_bytes(unpadded, 0, len(unpadded), "wide")
        # Non-datarel-sdata4 table_enc is rejected.
        wrong_enc = bytes([1, 0x1B, 0x03, 0x1B]) + padded[4:]
        with self.assertRaises(ValueError):
            patch_bytes(wrong_enc, 0, len(wrong_enc), "wide")

    def test_table_modes_reject_other_encodings_and_counts(self):
        hdr = bytes([1, 0x1B, 0x03, 0x3B, 0, 0, 0, 0]) + (1).to_bytes(4, "little") + bytes(8)
        for mode in ("unsorted", "short"):
            with self.assertRaises(ValueError):
                patch_bytes(hdr, 0, len(hdr), mode)
        udata8 = bytes([1, 0x1B, 0x04, 0x3B]) + bytes(20)
        with self.assertRaises(ValueError):
            patch_bytes(udata8, 0, len(udata8), "long")
        with self.assertRaises(ValueError):
            patch_bytes(hdr, 0, len(hdr), "bogus")

    def test_retags_build_id_per_mode(self):
        desc = bytes(range(1, 21))
        note = (4).to_bytes(4, "little") + (20).to_bytes(4, "little") + (3).to_bytes(4, "little") + b"GNU\x00" + desc
        buf = b"\xaa" * 4 + note
        expected_masks = {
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
        self.assertEqual(set(expected_masks), set(MODES))
        ids = {}
        for mode, mask in expected_masks.items():
            retagged = retag_build_id(buf, 4, len(note), mode)
            self.assertEqual(retagged[:-1], buf[:-1])
            self.assertEqual(retagged[-1], desc[-1] ^ mask)
            ids[mode] = retagged[-20:]
        self.assertEqual(len(set(ids.values())), len(MODES))
        self.assertNotIn(desc, ids.values())
        with self.assertRaises(ValueError):
            retag_build_id(buf, 4, len(note), "bogus")
        with self.assertRaises(ValueError):
            retag_build_id(buf[:-1] + b"\x00" * 0, 4, len(note) - 5, "short")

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
