# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
import unittest

from check_cases import columns_at, parse_frames

FRAMES = """\
Contents of the .eh_frame section:


00000000 0000000000000014 00000000 CIE "zR" cf=1 df=-8 ra=11
   LOC           CFA      ra
0000000000000000 rsp+8    c-8

00000018 0000000000000014 0000001c FDE cie=00000000 pc=0000000000001000..0000000000001010
   LOC           CFA      ra
0000000000001000 rsp+8    c-8
0000000000001004 rsp+48   c-8
000000000000100f rsp+8    c-8

00000030 000000000000001c 00000000 CIE "zR" cf=1 df=8 ra=16
   LOC           CFA      rbp   ra
0000000000000000 rsp+8    u     c-8

00000050 0000000000000018 00000024 FDE cie=00000030 pc=0000000000001000..0000000000001020
   LOC           CFA      rbp   ra
0000000000001000 rsp+8    u     c-8
0000000000001004 rsp+48   c-16  c-8
"""


class FrameColumnsTest(unittest.TestCase):
    def test_each_fde_keeps_its_own_columns(self):
        tables = parse_frames(FRAMES)
        self.assertEqual([(lo, hi, cols) for lo, hi, cols, _ in tables], [
            (0x1000, 0x1010, ["CFA", "ra"]),
            (0x1000, 0x1020, ["CFA", "rbp", "ra"]),
        ])
        # Two FDEs share a start: the first covering one wins, with its
        # own column names rather than the other FDE's.
        self.assertEqual(columns_at(tables, 0x1008), {"CFA": "rsp+48", "ra": "c-8"})
        self.assertEqual(columns_at(tables, 0x1018), {"CFA": "rsp+48", "rbp": "c-16", "ra": "c-8"})
        self.assertEqual(columns_at(tables, 0x2000), {})


if __name__ == "__main__":
    unittest.main()
