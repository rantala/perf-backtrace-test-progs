# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import unittest
from unittest.mock import patch

from check_debuginfod import check_control


class DebuginfodControlTest(unittest.TestCase):
    @patch("builtins.print")
    def test_check_last_chain_even_without_a_trailing_separator(self, _print):
        leaf = "123 1.0:\n    401000 [unknown] (/tmp/c-debuginfod)"
        caller = "\n    401010 shlib_cb (/tmp/c-debuginfod)"
        check_control(leaf)
        for prefix in ("", leaf + "\n\n"):
            with self.subTest(prefix=prefix), self.assertRaisesRegex(ValueError, "shlib_cb"):
                check_control(prefix + leaf + caller)

    def test_no_workload_samples(self):
        with self.assertRaisesRegex(ValueError, "no samples"):
            check_control("123 1.0:\n    401000 foo (/tmp/other)")
