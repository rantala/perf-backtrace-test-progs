# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_exec_self import check, read_expected
from compare import UNPARSED


class CheckExecSelfTest(unittest.TestCase):
    def write_expected(self, tmp, text):
        path = Path(tmp) / "expected.txt"
        path.write_text(text, encoding="utf-8")
        return path

    def test_rejects_malformed_expected(self):
        for bad in (
            "",
            "123 0x10 0x20 0x30\n",
            "abc 0x10 0x20 0x30 0x40\n",
            "0 0x10 0x20 0x30 0x40\n",
            "123 0x0 0x20 0x30 0x40\n",
            "123 0x20 0x20 0x30 0x40\n",
            "123 0x30 0x20 0x30 0x40\n",
            "123 zz 0x20 0x30 0x40\n",
        ):
            with tempfile.TemporaryDirectory() as tmp, self.subTest(bad=bad):
                path = self.write_expected(tmp, bad)
                with self.assertRaises(ValueError):
                    read_expected(path)

    @patch("builtins.print")
    @patch("check_exec_self.perf_script")
    def test_checks_exact_caller_addresses_and_errors(self, perf, _print):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_expected(
                tmp, "42 0x555500001000 0x555500001060 0x555500001123 0x555500001234\n"
            )
            k1 = ("42", "1.0", 0)
            k2 = ("42", "1.1", 0)
            sampled = {
                k1: [("exec_leaf", "/tmp/exec-self", 0x555500001010)],
                k2: [("exec_leaf", "/tmp/exec-self", 0x555500001020)],
            }
            good = {
                k1: [
                    ("exec_leaf", "/tmp/exec-self", 0x555500001010),
                    ("exec_caller", "/tmp/exec-self", 0x555500001123),
                    ("main", "/tmp/exec-self", 0x555500001234),
                ],
                k2: [
                    ("exec_leaf", "/tmp/exec-self", 0x555500001020),
                    ("exec_caller", "/tmp/exec-self", 0x555500001123),
                    ("main", "/tmp/exec-self", 0x555500001234),
                ],
            }
            perf.side_effect = [(sampled, 0), (good, 0), (good, 0)]
            self.assertTrue(check("perf", Path("perf.data"), path))

            # Misresolved sample IP inside exec_leaf's address range stays in the
            # denominator and must fail rather than being silently dropped.
            misresolved_sampled = {
                k1: sampled[k1],
                k2: [("[unknown]", "[unknown]", 0x555500001020)],
            }
            partial_good = {k1: good[k1], k2: []}
            perf.side_effect = [(misresolved_sampled, 0), (partial_good, 0), (partial_good, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))

            # Plausible symbols at a wrong caller IP must fail.
            wrong_ip = {
                **good,
                k2: [good[k2][0], ("exec_caller", "/tmp/exec-self", 0x10001123), good[k2][2]],
            }
            perf.side_effect = [(sampled, 0), (wrong_ip, 0), (good, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))

            # Missing sample fails.
            perf.side_effect = [(sampled, 0), ({k1: good[k1]}, 0), (good, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))

            # Unparsed frame in either sampled or unwound output fails.
            unparsed = {**good, k2: [(UNPARSED, "bad", 0x1)]}
            perf.side_effect = [(sampled, 0), (good, 0), (unparsed, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))
            perf.side_effect = [({**sampled, ("42", "1.2", 0): [(UNPARSED, "bad", 0x1)]}, 0), (good, 0), (good, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))

            # No matching samples raises ValueError.
            perf.side_effect = [({("99", "1.0", 0): [("exec_leaf", "/tmp/exec-self", 0x555500001010)]}, 0)]
            with self.assertRaisesRegex(ValueError, "no samples"):
                check("perf", Path("perf.data"), path)

            # Reported lost samples fail even when all replayed chains match.
            def with_loss(_perf, _data, style=None, **kwargs):
                if style == "libunwind":
                    kwargs["seen_losses"].add(("lost", "1"))
                return (sampled if style is None else good), 0

            perf.side_effect = with_loss
            self.assertFalse(check("perf", Path("perf.data"), path))


if __name__ == "__main__":
    unittest.main()
