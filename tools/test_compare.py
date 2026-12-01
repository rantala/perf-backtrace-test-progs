# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
import unittest

from compare import classify, complete, fmt, parse


class CompareTest(unittest.TestCase):
    def test_preserves_samples_with_the_same_tid_and_time(self):
        samples = parse(
            "123 1.234:\n    401000 first (/tmp/workload)\n\n"
            "123 1.234:\n    401010 second (/tmp/workload)\n"
        )
        self.assertEqual(
            [chain[0][0] for chain in samples.values()], ["first", "second"]
        )

    def test_unnamed_frames_distinguish_instruction_pointers(self):
        first = parse("123 1.234:\n    401000 [unknown] (/tmp/sectionless)\n")
        second = parse("123 1.234:\n    401010 [unknown] (/tmp/sectionless)\n")
        sample = ("123", "1.234", 0)
        self.assertEqual(classify(first[sample], second[sample]), ("diverge", 0))
        self.assertIn("0x401000", fmt(first[sample][0]))

    def test_named_frames_compare_by_symbol(self):
        first = parse("123 1.234:\n    401000 spin (/tmp/workload)\n")
        second = parse("123 1.234:\n    401001 spin (/tmp/workload)\n")
        sample = ("123", "1.234", 0)
        self.assertEqual(classify(first[sample], second[sample]), ("same", None))

    def test_deleted_dso_and_cpp_symbols_parse(self):
        text = (
            "123 1.234:\n"
            "    401000 foo(int, bar()) (/tmp/libwork.so (deleted))\n"
            "    401020 [unknown] (/memfd:jit (deleted))\n"
        )
        frames = parse(text)[("123", "1.234", 0)]
        self.assertEqual(
            frames,
            [
                ("foo(int, bar())", "libwork.so (deleted)", None),
                ("[unknown]", "memfd:jit (deleted)", 0x401020),
            ],
        )

    def test_fmt_shows_dso_when_requested(self):
        frame = ("plugin_run", "libplugin-a.so", None)
        self.assertEqual(fmt(frame), "plugin_run")
        self.assertEqual(fmt(frame, show_dso=True), "plugin_run [libplugin-a.so]")

    def test_start_context_is_complete_root(self):
        frames = parse("123 1.234:\n    401000 spin (/tmp/corner)\n    7f0000 __start_context (/lib/libc.so.6)\n")[
            ("123", "1.234", 0)
        ]
        self.assertTrue(complete(frames))


if __name__ == "__main__":
    unittest.main()
