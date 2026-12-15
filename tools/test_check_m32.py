# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
import unittest

from check_m32 import cfa_rows, leb128


class CfaRowsTest(unittest.TestCase):
    def test_advance_forms_place_each_offset(self):
        insns = bytes(
            (
                0x43, 0x0E, 32,  # advance_loc 3, def_cfa_offset 32
                0x02, 70, 0x0E, 36,  # advance_loc1 70
                0x03, 0x00, 0x01, 0x0E, 40,  # advance_loc2 256
                0x04, 0x00, 0x00, 0x01, 0x00, 0x0E, 4,  # advance_loc4 65536
                0x00, 0x00,  # padding
            )
        )
        self.assertEqual(
            cfa_rows(insns, 1),
            [(3, 32), (73, 36), (329, 40), (65865, 4)],
        )

    def test_code_alignment_scales_every_advance(self):
        self.assertEqual(cfa_rows(bytes((0x41, 0x0E, 8, 0x02, 2, 0x0E, 4)), 4), [(4, 8), (12, 4)])

    def test_multibyte_offset(self):
        self.assertEqual(cfa_rows(bytes((0x0E, 0x80, 0x01)), 1), [(0, 128)])

    def test_unexpected_opcode_adds_a_marker(self):
        rows = cfa_rows(bytes((0x41, 0x0E, 32, 0x0C, 4, 8)), 1)
        self.assertEqual(rows, [(1, 32), (1, "opcode 0xc")])


class Leb128Test(unittest.TestCase):
    def test_signed_and_unsigned(self):
        self.assertEqual(leb128(bytes((0x7C,)), 0, signed=True), (-4, 1))
        self.assertEqual(leb128(bytes((0x7C,)), 0), (124, 1))
        self.assertEqual(leb128(bytes((0xE5, 0x8E, 0x26)), 0), (624485, 3))


if __name__ == "__main__":
    unittest.main()
