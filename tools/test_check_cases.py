# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
import unittest

from unittest.mock import patch

from check_cases import (
    columns_at,
    compare_frame_rows,
    eh_hdr_info,
    llvm_frame_rows,
    llvm_rule,
    parse_frames,
    readelf_frame_rows,
    readelf_rule,
    row_rules,
)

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
        self.assertEqual([pc for pc, _ in tables[0][3]], [0x1000, 0x1004, 0x100f])
        # Two FDEs share a start: the first covering one wins, with its
        # own column names rather than the other FDE's.
        self.assertEqual(columns_at(tables, 0x1008), {"CFA": "rsp+48", "ra": "c-8"})
        self.assertEqual(columns_at(tables, 0x1018), {"CFA": "rsp+48", "rbp": "c-16", "ra": "c-8"})
        self.assertEqual(columns_at(tables, 0x2000), {})


if __name__ == "__main__":
    unittest.main()


READELF_ROWS = """\
Contents of the .eh_frame section:


00000000 0000000000000014 00000000 CIE "zR" cf=1 df=-8 ra=16
   LOC           CFA      ra
0000000000000000 rsp+8    c-8

00000018 0000000000000024 0000001c FDE cie=00000000 pc=0000000000001000..0000000000001020
   LOC           CFA      rbx   r130  ra
0000000000001000 rsp+8    u     u     c-8
0000000000001004 rsp+16   c-16  u     r3 (rbx)
0000000000001008 r131+0   s     v+8   exp
000000000000100c rbp+16   u     u     vexp

00000040 0000000000000014 00000000 CIE "zR" cf=1 df=-8 ra=11
   LOC           CFA      ra
0000000000000000 rsp+8    c-8

00000058 0000000000000014 00000044 FDE cie=00000040 pc=0000000000001020..0000000000001030
   LOC           CFA      ra
0000000000001020 rsp+8    c-8
"""

LLVM_ROWS = """\
.eh_frame contents:

00000000 00000014 00000000 CIE
  Return address column: 16

  CFA=RSP+8: RIP=[CFA-8]

00000018 00000024 0000001c FDE cie=00000000 pc=00001000...00001020
  DW_CFA_advance_loc: 4 to 0x1004

  0x1000: CFA=RSP+8: RIP=[CFA-8]
  0x1004: CFA=RSP+16: RBX=[CFA-16], RIP=RBX
  0x1008: CFA=R17: RBX=same, R16=CFA+8, RIP=[DW_OP_breg7 RSP+0, DW_OP_deref]
  0x100c: CFA=RBP+16: RBX=undefined, RIP=DW_OP_breg7 RSP+0, DW_OP_lit1, DW_OP_plus

00000058 00000014 00000044 FDE cie=00000040 pc=00001020...00001030

  0x1020: CFA=RSP+8: R11=[CFA-8]
"""


class FrameRowsTest(unittest.TestCase):
    def test_rules_normalize_to_the_same_form(self):
        self.assertEqual(row_rules("rsp+16   c-16  r3 (rbx) "), ["rsp+16", "c-16", "r3"])
        self.assertEqual([readelf_rule(r) for r in ("rsp+8", "r131+0", "rbp-8", "c-8", "v+8", "s", "exp")],
                         ["r7+8", "r131+0", "r6-8", "c-8", "v+8", "s", "exp"])
        self.assertEqual(llvm_rule("RBP", cfa=True), "r6+0")
        self.assertEqual(llvm_rule("R16"), "r130")
        self.assertEqual(llvm_rule("[CFA]"), "c+0")
        self.assertEqual(llvm_rule("CFA-8"), "v-8")
        self.assertEqual(llvm_rule("DW_OP_breg7 RSP+8, DW_OP_deref", cfa=True), "exp")

    def test_decoders_agree_including_the_cie_return_column(self):
        readelf = readelf_frame_rows(READELF_ROWS)
        llvm = llvm_frame_rows(LLVM_ROWS)
        self.assertEqual(llvm[(1, 0x18)][0x1008], {"CFA": "r131+0", 3: "s", 130: "v+8", 16: "exp"})
        self.assertEqual(readelf[(1, 0x58)][0x1020], {"CFA": "r7+8", 11: "c-8"})
        self.assertEqual(compare_frame_rows(readelf, llvm), (5, []))

    def test_a_differing_rule_is_reported(self):
        llvm = llvm_frame_rows(LLVM_ROWS.replace("CFA=RBP+16", "CFA=RBP+0"))
        compared, mismatches = compare_frame_rows(readelf_frame_rows(READELF_ROWS), llvm)
        self.assertEqual(compared, 5)
        self.assertEqual(len(mismatches), 1)
        self.assertIn("0x100c", mismatches[0])

    def test_missing_fdes_and_rows_are_reported(self):
        readelf = readelf_frame_rows(READELF_ROWS)
        no_row = llvm_frame_rows(LLVM_ROWS.replace("  0x1004: CFA=RSP+16: RBX=[CFA-16], RIP=RBX\n", ""))
        self.assertIn("0x1004", " ".join(compare_frame_rows(readelf, no_row)[1]))
        no_fde = llvm_frame_rows(LLVM_ROWS.split("00000058")[0])
        self.assertEqual(compare_frame_rows(readelf, no_fde)[1], ["FDE 0x58 only in readelf"])

    def test_fde_without_instructions_takes_the_cie_row(self):
        text = READELF_ROWS.replace(
            "   LOC           CFA      ra\n0000000000001020 rsp+8    c-8\n", "")
        self.assertEqual(readelf_frame_rows(text)[(1, 0x58)], {0x1020: {"CFA": "r7+8", 11: "c-8"}})


class EhHdrInfoTest(unittest.TestCase):
    def test_decodes_sdata8_tables_and_pointers(self):
        va = 0x40017C
        eh_va = 0x4001C0
        entries = [(0x100401000, 0x4001D8), (0x100401010, 0x4001F0)]
        table = b"".join(
            (loc - va).to_bytes(8, "little", signed=True) + (fde - va).to_bytes(8, "little", signed=True)
            for loc, fde in entries
        )
        hdr_wide = (
            bytes([1, 0x1B, 0x03, 0x3C])
            + (eh_va - (va + 4)).to_bytes(4, "little", signed=True)
            + (2).to_bytes(4, "little")
            + table
        )
        with patch("check_cases.section_bytes", return_value=(va, hdr_wide)):
            info = eh_hdr_info("unused")
        self.assertEqual(info, {
            "version": 1, "ptr_enc": 0x1B, "table_enc": 0x3C,
            "eh_frame": eh_va, "count": 2, "entries": entries, "room": 2,
        })
        hdr_far = (
            bytes([1, 0x1C, 0x03, 0x3C])
            + (eh_va - (va + 4)).to_bytes(8, "little", signed=True)
            + (2).to_bytes(4, "little")
            + table
        )
        with patch("check_cases.section_bytes", return_value=(va, hdr_far)):
            info = eh_hdr_info("unused")
        self.assertEqual(info, {
            "version": 1, "ptr_enc": 0x1C, "table_enc": 0x3C,
            "eh_frame": eh_va, "count": 2, "entries": entries, "room": 2,
        })
        with patch("check_cases.section_bytes", return_value=(va, hdr_far[:15])):
            self.assertIsNone(eh_hdr_info("unused"))
