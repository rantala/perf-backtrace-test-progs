# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import unittest

from check_bolt import check_layout

HEADERS = """
  [14] .bolt.org.text    PROGBITS  001100 001100 000600 00 AX
  [28] .text             PROGBITS  400000 400000 000300 00 AX
  [29] .text.cold        PROGBITS  400400 400400 000200 00 AX
  [30] .text.cold.1      PROGBITS  400600 400600 000200 00 AX
  [46] .note.bolt_info   NOTE      000000 604000 000100 00 A
"""
SYMBOLS = {
    "spin": (0x400000, 0x400020),
    "main": (0x400020, 0x400040),
    "spin.cold.0": (0x400400, 0x400420),
    "spin.cold.1": (0x400600, 0x400620),
}


class BoltCheckTest(unittest.TestCase):
    def check(self, symbols=SYMBOLS, fdes=SYMBOLS.values(), names=("spin", "main")):
        check_layout("exe", HEADERS, symbols, fdes, names, split=True)

    def test_unsplit_dso(self):
        symbols = {"lib_inner": SYMBOLS["spin"], "lib_outer": SYMBOLS["main"]}
        check_layout("dso", HEADERS, symbols, symbols.values(), symbols)
        with self.assertRaisesRegex(SystemExit, "FDE covering lib_outer"):
            check_layout("dso", HEADERS, symbols, [symbols["lib_inner"]], symbols)

    def test_missing_sections(self):
        for section in (".bolt.org.text", ".note.bolt_info", ".text"):
            headers = HEADERS.replace(f"] {section} ", "] .removed ")
            message = "missing .text" if section == ".text" else "missing BOLT"
            with self.subTest(section=section), self.assertRaisesRegex(SystemExit, message):
                check_layout("exe", headers, SYMBOLS, SYMBOLS.values(), ["spin"])

    def test_order(self):
        self.check()
        with self.assertRaisesRegex(SystemExit, "order"):
            self.check(names=("main", "spin"))

    def test_each_fragment_needs_cfi(self):
        for name in SYMBOLS:
            with self.subTest(name=name), self.assertRaisesRegex(SystemExit, "FDE"):
                self.check(fdes=[v for k, v in SYMBOLS.items() if k != name])

    def test_unrelated_split_is_insufficient(self):
        symbols = {k: v for k, v in SYMBOLS.items() if ".cold." not in k}
        symbols["startup.cold.0"] = SYMBOLS["spin.cold.0"]
        with self.assertRaisesRegex(SystemExit, "split spin"):
            self.check(symbols)

    def test_misplaced_fragment(self):
        with self.assertRaisesRegex(SystemExit, "misplaced"):
            self.check({**SYMBOLS, "spin.cold.0": SYMBOLS["spin"]})
