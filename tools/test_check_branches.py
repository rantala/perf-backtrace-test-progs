# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import io
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from check_branches import (
    Call,
    SYMBOL_RE,
    branch_stacks,
    check,
    function,
    reference,
    report,
    script_lines,
)
from compare import parse


def call(site, caller, callee):
    return ("CALL", Call(site, caller, callee))


RET = ("RET", Call(0, "", ""))


def frame(symbol, address):
    return (symbol, "workload", address)


class CheckBranchesTest(unittest.TestCase):
    def test_returned_calls_cancel_and_open_calls_form_the_reference(self):
        entries = [
            call(0x1010, "mid", "leaf"),
            RET,
            call(0x1008, "mid", "helper"),
            call(0x1000, "outer", "mid"),
        ]
        self.assertEqual(reference("leaf", entries), ([0x1010, 0x1000], False))

    def test_reference_ends_where_a_signal_handler_was_entered(self):
        entries = [
            call(0x2000, "handler", "spin"),
            call(0x1000, "outer", "interrupted"),
        ]
        self.assertEqual(reference("spin", entries), ([0x2000], False))

    def test_a_call_made_by_the_sampled_function_has_a_missing_return(self):
        entries = [call(0x1010, "loop", "leaf"), call(0x1000, "outer", "loop")]
        self.assertEqual(reference("loop", entries), ([], False))

    def test_the_newest_call_may_enter_a_tail_caller(self):
        entries = [call(0x1010, "outer", "tail_caller")]
        self.assertEqual(reference("leaf", entries), ([0x1010], True))

    def test_callers_are_reported_inside_their_call_instruction(self):
        chain = [frame("leaf", 0x3000), frame("mid", 0x1014), frame("outer", 0x1004)]
        self.assertEqual(check(chain, [0x1010, 0x1000], False), ("agree", 2, None))
        self.assertEqual(check(chain, [0x1010, 0x1100], False), ("mismatch", 1, 2))
        self.assertEqual(check(chain[:2], [0x1010, 0x1000], False), ("stopped", 1, 2))

    def test_inlined_frames_are_not_callers(self):
        chain = [
            frame("leaf", 0x3000),
            ("inline", "inlined", 0x3000),
            frame("mid", 0x1014),
        ]
        self.assertEqual(check(chain, [0x1010], False)[0], "agree")

    def test_an_unparsed_caller_is_checked_by_its_address(self):
        text = (
            "1 2.0:\n    3000 leaf (workload)\n"
            "    1014 mid (/tmp/x)y/lib.so)\n    1004 outer (workload)\n"
        )
        chain = parse(text, keep_ip=True)[("1", "2.0", 0)]
        self.assertEqual(check(chain, [0x1010, 0x1000], False), ("agree", 2, None))
        self.assertEqual(check(chain, [0x2010, 0x1000], False), ("mismatch", 0, 1))

    def test_an_indirect_reference_may_start_at_caller_two(self):
        chain = [frame("leaf", 0x3000), frame("mid", 0x2004), frame("outer", 0x1014)]
        self.assertEqual(check(chain, [0x1010], True), ("shifted", 1, None))
        self.assertEqual(check(chain, [0x1010], False), ("mismatch", 0, 1))

    def test_unpaired_branch_stacks_are_reported(self):
        def script_lines(perf, data, field):
            if field == "brstack":
                yield (("1", "2.0", 0), "0x1000/0x2000/P/-/-/0/CALL/NON_SPEC_CORRECT_PATH ")
            else:
                yield (
                    ("1", "2.0", 0),
                    "outer+0x0/leaf+0x0/P/-/-/0/CALL/NON_SPEC_CORRECT_PATH "
                    "mid+0x0/helper+0x0/P/-/-/0/CALL/NON_SPEC_CORRECT_PATH ",
                )

        with patch("check_branches.script_lines", script_lines):
            stacks, unpaired = branch_stacks("perf", "data")
        self.assertEqual(stacks, {})
        self.assertEqual([key for key, _, _ in unpaired], [("1", "2.0", 0)])

    def test_samples_missing_from_one_output_are_unpaired(self):
        entry = "0x1000/0x2000/P/-/-/0/CALL/NON_SPEC_CORRECT_PATH "
        symbol = "outer+0x0/leaf+0x0/P/-/-/0/CALL/NON_SPEC_CORRECT_PATH "

        def script_lines(perf, data, field):
            if field == "brstack":
                yield (("1", "2.0", 0), entry)
                yield (("1", "3.0", 0), entry)
            else:
                yield (("1", "2.0", 0), symbol)
                yield (("1", "4.0", 0), symbol)

        with patch("check_branches.script_lines", script_lines):
            stacks, unpaired = branch_stacks("perf", "data")
        self.assertEqual(list(stacks), [("1", "2.0", 0)])
        self.assertEqual(
            unpaired, [(("1", "3.0", 0), entry, None), (("1", "4.0", 0), None, symbol)]
        )

    def test_unpaired_samples_fail_after_the_paired_ones_are_reported(self):
        key = ("1", "2.0", 0)
        stacks = {key: [call(0x1010, "mid", "leaf")]}
        chain = [frame("leaf", 0x3000), frame("mid", 0x1014)]
        for unpaired, expected in (([], True), ([(("1", "3.0", 0), "0x1/0x2/P/-/-/0/CALL/- ", None)], False)):
            with (
                self.subTest(unpaired=unpaired),
                patch("check_branches.branch_stacks", return_value=(stacks, unpaired)),
                patch("check_branches.perf_script", return_value=({key: chain}, 0)),
                redirect_stdout(io.StringIO()) as out,
                redirect_stderr(io.StringIO()) as err,
            ):
                self.assertEqual(report("prog", "perf", "prog.data", 1), expected)
            self.assertIn("libdw: agree 1,", out.getvalue())
            self.assertEqual("brstacksym: <no line>" in err.getvalue(), not expected)

    def test_lost_samples_fail_report_and_script_lines(self):
        lost_msg = "Processed 3 samples and lost 33.33%!\n"
        res = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="1 2.0: 0x1/0x2/P/-/-/0/CALL/-\n", stderr=lost_msg
        )
        seen = set()
        with (
            patch("check_branches.subprocess.run", return_value=res),
            redirect_stderr(io.StringIO()) as err,
        ):
            lines = list(script_lines("perf", "prog.data", "brstack", seen_losses=seen))
        self.assertEqual(len(lines), 1)
        self.assertTrue(seen)
        self.assertIn("lost 33.33%", err.getvalue())

        key = ("1", "2.0", 0)
        stacks = {key: [call(0x1010, "mid", "leaf")]}
        chain = [frame("leaf", 0x3000), frame("mid", 0x1014)]

        def branches_with_loss(_perf, _data, *, seen_losses=None):
            seen_losses.add(("lost", "1"))
            return stacks, []

        def script_with_loss(_perf, _data, style=None, **kwargs):
            if style == "libdw":
                kwargs["seen_losses"].add(("lost", "2"))
            return {key: chain}, 0

        for label, b_fn, s_fn in (
            ("branch_stacks", branches_with_loss, lambda *_a, **_kw: ({key: chain}, 0)),
            ("perf_script", lambda *_a, **_kw: (stacks, []), script_with_loss),
        ):
            with (
                self.subTest(source=label),
                patch("check_branches.branch_stacks", side_effect=b_fn),
                patch("check_branches.perf_script", side_effect=s_fn),
                redirect_stdout(io.StringIO()),
                redirect_stderr(io.StringIO()) as err,
            ):
                self.assertFalse(report("prog", "perf", "prog.data", 1))
                self.assertIn("lost samples or chunks", err.getvalue())

    def test_symbols_with_slashes_and_spaces_parse(self):
        text = (
            "internal/cpu.doinit+0x1d/runtime.x+0x0/P/-/-/0/CALL/NON_SPEC_CORRECT_PATH "
            "<&dyn Fn() + Sync>::call+0x4/foo@plt+0x0/-/-/-/0/IND_CALL/- "
        )
        symbols = [
            (function(a), function(b), kind) for a, b, kind in SYMBOL_RE.findall(text)
        ]
        self.assertEqual(
            symbols,
            [
                ("internal/cpu.doinit", "runtime.x", "CALL"),
                ("<&dyn Fn() + Sync>::call", "foo", "IND_CALL"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
