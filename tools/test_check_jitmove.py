# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from check_jitmove import check_elf, phase_hits, read_ranges


class CheckJitmoveTest(unittest.TestCase):
    def test_move_and_reuse_require_different_ranges(self):
        path = Mock()
        path.read_text.return_value = "before 100 120\nafter 110 130\n"
        with self.assertRaisesRegex(ValueError, "overlap"):
            read_ranges(path, False)
        path.read_text.return_value = "before 100 120 30\nafter 110 130 40\n"
        with self.assertRaisesRegex(ValueError, "identical"):
            read_ranges(path, True)
        path.read_text.return_value = "before 100 120 40\nafter 100 120 30\n"
        with self.assertRaisesRegex(ValueError, "increasing"):
            read_ranges(path, True)

    def test_load_boundary_is_exclusive_for_first_function(self):
        keys = [("1", f"12345678.00000000{i}", 0) for i in range(4)]
        samples = {key: [("[unknown]", "?", 42)] for key in keys}
        samples[keys[-1]] = [("other", "other", 43)]
        start = 12345678000000001
        before = phase_hits(samples, 40, 43, start, start + 1)
        after = phase_hits(samples, 40, 43, start + 1, 0)
        self.assertEqual(list(before), [keys[1]])
        self.assertEqual(list(after), [keys[2]])

    @patch("check_jitmove.subprocess.check_output")
    def test_replacement_does_not_inherit_metadata(self, output):
        path = Path("jitted-1-2.so")
        output.return_value = ".text .eh_frame .eh_frame_hdr"
        with self.assertRaisesRegex(ValueError, "unwind"):
            check_elf(path, {15}, False)
        output.side_effect = [".text .debug_line", "jitmove.pseudo:11\n"]
        with self.assertRaisesRegex(ValueError, "jitmove.pseudo:21"):
            check_elf(path, {15}, False)
