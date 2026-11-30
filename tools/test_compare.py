# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
import unittest

from compare import classify, fmt, parse


class CompareTest(unittest.TestCase):
    def test_unnamed_frames_distinguish_instruction_pointers(self):
        first = parse("123 1.234:\n    401000 [unknown] (/tmp/sectionless)\n")
        second = parse("123 1.234:\n    401010 [unknown] (/tmp/sectionless)\n")
        sample = ("123", "1.234")
        self.assertEqual(classify(first[sample], second[sample]), ("diverge", 0))
        self.assertIn("0x401000", fmt(first[sample][0]))

    def test_named_frames_compare_by_symbol(self):
        first = parse("123 1.234:\n    401000 spin (/tmp/workload)\n")
        second = parse("123 1.234:\n    401001 spin (/tmp/workload)\n")
        sample = ("123", "1.234")
        self.assertEqual(classify(first[sample], second[sample]), ("same", None))


if __name__ == "__main__":
    unittest.main()
