# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import Mock, patch

from check_jitmove import check, check_elf, main, phase_hits, read_ranges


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

    @patch("builtins.print")
    @patch("check_jitmove.check_elf")
    @patch("check_jitmove.perf_script")
    def test_strict_reuse_checks_both_phases_and_both_unwinders(self, perf, _elf, _print):
        ranges = Mock()
        ranges.read_text.return_value = "pid 42\nbefore 100 120 10\nafter 100 120 20\n"
        args = Namespace(
            reuse=True, strict=True, require_tmp=False, ranges=ranges, data=Path("jit.data"), perf="perf"
        )
        before = ("1", "0.000000015", 0)
        after = ("1", "0.000000025", 0)
        leaves = {
            before: [("jitmove_spin", "jitted-1-1.so", 0x110)],
            after: [("jitreuse_spin", "jitted-1-2.so", 0x110)],
        }
        caller = ("jitmove_caller", "jitmove", 0x400000)
        good = {before: leaves[before] + [caller], after: leaves[after]}
        for report, expected in (
            (good, True),
            (leaves, False),
            ({**good, after: leaves[after] + [caller]}, False),
            ({**good, after: []}, False),
        ):
            with self.subTest(report=report):
                perf.side_effect = [(leaves, 0), (good, 0), (report, 0)]
                self.assertEqual(check(args), expected)
        args.strict = False
        perf.side_effect = [(leaves, 0), (good, 0), ({}, 0)]
        self.assertTrue(check(args))
        # --require-tmp rejects non-/tmp paths and accepts /tmp/jitted-*.so paths.
        args.require_tmp = True
        perf.side_effect = [(leaves, 0), (good, 0), (good, 0)]
        self.assertFalse(check(args))
        tmp_leaves = {
            before: [("jitmove_spin", "/tmp/jitted-1-1.so", 0x110)],
            after: [("jitreuse_spin", "/tmp/jitted-1-2.so", 0x110)],
        }
        tmp_good = {before: tmp_leaves[before] + [caller], after: tmp_leaves[after]}
        perf.side_effect = [(tmp_leaves, 0), (tmp_good, 0), (tmp_good, 0)]
        self.assertTrue(check(args))

    @patch("builtins.print")
    @patch("check_jitmove.perf_script")
    def test_strict_move_checks_both_phases_and_both_unwinders(self, perf, _print):
        ranges = Mock()
        ranges.read_text.return_value = "before 100 120\nafter 200 220\n"
        args = Namespace(
            reuse=False, strict=True, require_tmp=False, ranges=ranges, data=Path("jit.data"), perf="perf"
        )
        before = ("1", "0.1", 0)
        after = ("1", "0.2", 0)
        leaves = {
            before: [("jitmove_spin", "jitted-1-1.so", 0x110)],
            after: [("jitmove_spin", "jitted-1-1.so", 0x210)],
        }
        caller = ("jitmove_caller", "jitmove", 0x400000)
        good = {before: leaves[before] + [caller], after: leaves[after] + [caller]}
        for report, expected in (
            (good, True),
            ({before: good[before], after: leaves[after]}, False),
            ({before: leaves[before], after: good[after]}, False),
            ({before: good[before], after: []}, False),
        ):
            with self.subTest(report=report):
                perf.side_effect = [(leaves, 0), (good, 0), (report, 0)]
                self.assertEqual(check(args), expected)
        args.strict = False
        perf.side_effect = [(leaves, 0), (good, 0), ({}, 0)]
        self.assertTrue(check(args))
        with patch("sys.argv", ["check_jitmove.py", "--strict", "jit.data", "ranges.txt"]):
            with patch("check_jitmove.check", return_value=True) as mock_check:
                self.assertEqual(main(), 0)
                self.assertTrue(mock_check.call_args.args[0].strict)
                self.assertFalse(mock_check.call_args.args[0].reuse)

    @patch("builtins.print")
    @patch("check_jitmove.perf_script")
    def test_require_tmp_applies_to_a_move(self, perf, _print):
        ranges = Mock()
        ranges.read_text.return_value = "before 100 120\nafter 200 220\n"
        args = Namespace(
            reuse=False, strict=False, require_tmp=True, ranges=ranges, data=Path("jit.data"), perf="perf"
        )
        for dso, expected in (("jitted-1-1.so", False), ("/tmp/jitted-1-1.so", True)):
            with self.subTest(dso=dso):
                sampled = {
                    ("1", "0.1", 0): [("jitmove_spin", dso, 0x110)],
                    ("1", "0.2", 0): [("jitmove_spin", dso, 0x210)],
                }
                perf.side_effect = [(sampled, 0), ({}, 0), ({}, 0)]
                self.assertEqual(check(args), expected)

    @patch("check_jitmove.subprocess.check_output")
    def test_replacement_does_not_inherit_metadata(self, output):
        path = Path("jitted-1-2.so")
        output.return_value = ".text .eh_frame .eh_frame_hdr"
        with self.assertRaisesRegex(ValueError, "unwind"):
            check_elf(path, {15}, False)
        output.side_effect = [".text .debug_line", "jitmove.pseudo:11\n"]
        with self.assertRaisesRegex(ValueError, "jitmove.pseudo:21"):
            check_elf(path, {15}, False)
