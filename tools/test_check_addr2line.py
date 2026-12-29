# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import sys
import unittest
from unittest.mock import patch

from check_addr2line import check_a2l_stderr, check_style, main, parse_srcline_script, parse_styles_arg
from compare import UNPARSED

FULL_OUTPUT = """\
123 1.000000001:
\t    5555000011f1 inline_leaf(unsigned long) (/tmp/inlines-cpp)
  inlines.cpp:17
\t    55550000127c inline_lv4(unsigned long)
  inlines.cpp:26 (inlined)
\t    55550000127c inline_lv3(unsigned long)
  inlines.cpp:32 (inlined)
\t    55550000127c inline_lv2(unsigned long)
  inlines.cpp:38 (inlined)
\t    55550000127c inline_lv1(unsigned long)
  inlines.cpp:44 (inlined)
\t    55550000127c inline_outer(unsigned long) (/tmp/inlines-cpp)
  inlines.cpp:49
\t    55550000108c main (/tmp/inlines-cpp)
  inlines.cpp:57
"""

UNPARSED_OUTPUT = """\
123 1.000000001:
\t    5555000011f1 inline_leaf(unsigned long) (/tmp/inlines-cpp)
  inlines.cpp:17
\t    55550000127c inline_lv4(unsigned long)
  inlines.cpp:26
\t    55550000108c main (/tmp/inlines-cpp)
  inlines.cpp:57
"""

BROKEN_OUTPUT = """\
123 1.000000001:
\t    5555000011f1 inline_leaf(unsigned long) (/tmp/inlines-cpp)
  inlines-cpp[11f1]
\t    55550000127c inline_outer(unsigned long) (/tmp/inlines-cpp)
  inlines-cpp[127c]
\t    55550000108c main (/tmp/inlines-cpp)
  inlines-cpp[108c]
"""


class CheckAddr2lineTest(unittest.TestCase):
    @patch("builtins.print")
    def test_parses_and_checks_inline_and_srcline_output(self, _print):
        key = ("123", "1.000000001", 0)
        sampled = {key: [("inline_leaf(unsigned long)", "/tmp/inlines-cpp", 0x5555000011F1)]}
        good = parse_srcline_script(FULL_OUTPUT)
        self.assertEqual(good[key][1], ("inline_lv4(unsigned long)", "", "inlines.cpp:26 (inlined)"))
        self.assertTrue(check_style("inlines-cpp", "llvm", sampled, good))

        # A missing "(dso)" without an "(inlined)" continuation still fails as unparsed.
        unparsed = parse_srcline_script(UNPARSED_OUTPUT)
        self.assertFalse(check_style("inlines-cpp", "llvm", sampled, unparsed))

        broken = parse_srcline_script(BROKEN_OUTPUT)
        self.assertEqual(broken[key][1], ("inline_outer(unsigned long)", "/tmp/inlines-cpp", "inlines-cpp[127c]"))
        self.assertFalse(check_style("inlines-cpp", "libdw", sampled, broken))

        # Missing sample or no qualifying samples must fail.
        self.assertFalse(check_style("inlines-cpp", "llvm", sampled, {}))
        self.assertFalse(check_style("inlines-cpp", "llvm", {}, good))

        # An extra sample in the style replay must fail too.
        extra_key = ("124", "2.000000001", 0)
        with_extra = dict(good)
        with_extra[extra_key] = good[key]
        self.assertFalse(check_style("inlines-cpp", "llvm", sampled, with_extra))

        # Line number 0 must not count as a valid workload srcline.
        zero_lines = FULL_OUTPUT.replace("inlines.cpp:17", "inlines.cpp:0")
        self.assertFalse(check_style("inlines-cpp", "llvm", sampled, parse_srcline_script(zero_lines)))

        # Unparsed sample IPs must fail instead of being silently dropped.
        bad_sampled = {**sampled, ("125", "3.000000001", 0): [(UNPARSED, "garbage", 0x1000)]}
        self.assertFalse(check_style("inlines-cpp", "llvm", bad_sampled, good))

    @patch("builtins.print")
    def test_main_fails_on_lost_samples(self, _print):
        key = ("123", "1.000000001", 0)
        sampled = {key: [("inline_leaf(unsigned long)", "/tmp/inlines-cpp", 0x5555000011F1)]}
        good = parse_srcline_script(FULL_OUTPUT)

        def fake_ps(_perf, data, **kwargs):
            kwargs["seen_losses"].add((data, "lost 1"))
            return sampled, 0.0

        with (
            patch.object(sys, "argv", ["check_addr2line.py", "--styles", "libdw", "inlines.data"]),
            patch("check_addr2line.perf_script", side_effect=fake_ps),
            patch("check_addr2line.run_style", return_value=good),
        ):
            self.assertEqual(main(), 1)

    def test_ignores_non_srcline_continuation_after_missing_srcline(self):
        key = ("123", "1.000000001", 0)
        text = (
            "123 1.000000001:\n"
            "\t    5555000011f1 inline_leaf(unsigned long) (/tmp/inlines-cpp)\n"
            "  not a source location\n"
            "\t    55550000108c main (/tmp/inlines-cpp)\n"
            "  inlines.cpp:57\n"
        )
        parsed = parse_srcline_script(text)
        self.assertEqual(
            parsed[key],
            [
                ("inline_leaf(unsigned long)", "/tmp/inlines-cpp", ""),
                ("main", "/tmp/inlines-cpp", "inlines.cpp:57"),
            ],
        )

    def test_rejects_unknown_styles_and_stderr_warnings(self):
        self.assertEqual(parse_styles_arg("libdw,llvm,addr2line"), ["libdw", "llvm", "addr2line"])
        with self.assertRaises(ValueError):
            parse_styles_arg("bogus")
        with self.assertRaises(ValueError):
            parse_styles_arg("llvm,none")
        check_a2l_stderr("", "llvm")
        with self.assertRaisesRegex(RuntimeError, "Unknown addr2line style"):
            check_a2l_stderr("Unknown addr2line style: bogus\n", "bogus")
        with self.assertRaisesRegex(RuntimeError, "not built into perf"):
            check_a2l_stderr("Error: libdw dwarf unwinding not built into perf\n", "libdw")


if __name__ == "__main__":
    unittest.main()
