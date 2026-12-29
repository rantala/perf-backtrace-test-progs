# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import subprocess
import sys
import unittest
from unittest.mock import patch

from check_convert_callchain import check_converted_attrs, check_recording, compare_chains, main
from compare import UNPARSED


class CheckConvertCallchainTest(unittest.TestCase):
    def test_check_converted_attrs(self):
        good = "cycles:u: sample_type: IP|TID|TIME|CALLCHAIN|PERIOD, read_format: ID\n"
        self.assertIsNone(check_converted_attrs(good))
        self.assertIsNotNone(check_converted_attrs("cycles:u: read_format: ID\n"))
        self.assertIsNotNone(check_converted_attrs("cycles:u: sample_type: IP|TID|TIME|PERIOD, read_format: ID\n"))
        self.assertIsNotNone(check_converted_attrs("cycles:u: sample_type: IP|CALLCHAIN|REGS_USER, read_format: ID\n"))
        self.assertIsNotNone(check_converted_attrs("cycles:u: sample_type: IP|CALLCHAIN|STACK_USER, read_format: ID\n"))

    @patch("builtins.print")
    def test_compare_chains(self, _print):
        k1 = ("1", "1.0", 0)
        k2 = ("1", "1.1", 0)
        chain1 = [("spin", "/tmp/p", 0x401000), ("main", "/tmp/p", 0x401100)]
        chain2 = [("spin", "/tmp/p", 0x401004), ("caller", "/tmp/p", 0x401080)]
        chain2_bad_ip = [("spin", "/tmp/p", 0x401004), ("caller", "/tmp/p", 0x401099)]
        direct = {k1: chain1, k2: chain2}
        self.assertTrue(compare_chains("p", "libdw", direct, dict(direct)))
        self.assertFalse(compare_chains("p", "libdw", {}, {}))
        # Empty direct and empty converted must not count as a parity pass.
        self.assertFalse(compare_chains("p", "libdw", {k1: [], k2: []}, {k1: [], k2: []}))
        self.assertFalse(compare_chains("p", "libdw", {k1: chain1, k2: []}, {k1: chain1, k2: []}))
        # Matching symbol names at a different IP must fail.
        self.assertFalse(compare_chains("p", "libdw", direct, {k1: chain1, k2: chain2_bad_ip}))
        self.assertFalse(compare_chains("p", "libdw", direct, {k1: chain1}))
        self.assertFalse(compare_chains("p", "libdw", direct, {**direct, ("1", "1.2", 0): chain1}))
        self.assertFalse(compare_chains("p", "libdw", direct, {k1: chain1, k2: chain1}))
        bad = {k1: chain1, k2: [(UNPARSED, "bad", 0x1)]}
        self.assertFalse(compare_chains("p", "libdw", direct, bad))
        self.assertFalse(compare_chains("p", "libdw", bad, bad))

    @patch("check_convert_callchain.subprocess.run")
    def test_check_recording_forwards_symfs_and_rejects_missing_backend(self, run):
        run.return_value = subprocess.CompletedProcess(
            ["perf"], 0, stdout="",
            stderr="Error: libunwind dwarf unwinding not built into perf\n",
        )
        with self.assertRaisesRegex(RuntimeError, "not built into perf"):
            check_recording("perf", "perf", "p.data", symfs="/tmp/symroot")
        inject_cmd = run.call_args.args[0]
        self.assertIn("--symfs", inject_cmd)
        self.assertIn("/tmp/symroot", inject_cmd)

    @patch("builtins.print")
    def test_main_fails_on_lost_samples(self, _print):
        def run_case(add_loss):
            def fake_check(_perf, _inject, data, **kwargs):
                if add_loss:
                    kwargs["seen_losses"].add((data, "lost 1"))
                return True

            with (
                patch.object(sys, "argv", ["check_convert_callchain.py", "p.data"]),
                patch("check_convert_callchain.check_recording", side_effect=fake_check),
            ):
                return main()

        self.assertEqual(run_case(False), 0)
        self.assertEqual(run_case(True), 1)


if __name__ == "__main__":
    unittest.main()
