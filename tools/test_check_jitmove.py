# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import os
import subprocess
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import Mock, patch

from check_jitmove import check, check_elf, elf_text_srclines, main, phase_hits, read_elf_refs, read_ranges
from compare import UNPARSED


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
            ({**good, after: leaves[after] + [("[unknown]", "[unknown]", 0xDEAD), caller]}, False),
            ({**good, after: leaves[after] + [("[unknown]", "[unknown]", 0xDEAD)]}, False),
            ({**good, after: leaves[after] + [("bogus", "jitmove", 0x400100)]}, False),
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

    @patch("check_jitmove.subprocess.check_output")
    @patch("check_jitmove.elf_text_bytes", return_value=b"\x90\x90\xc3")
    def test_elf_text_srclines_normalizes_paths(self, _text, output):
        output.return_value = "/tmp/jitmove.pseudo:10\njitmove.pseudo:11\n??:0\n"
        self.assertEqual(
            elf_text_srclines(Path("jitted-1-1.so")),
            ("jitmove.pseudo:10", "jitmove.pseudo:11", "??:0"),
        )
        env = output.call_args.kwargs["env"]
        self.assertEqual(env["LC_ALL"], "C")
        self.assertEqual(env["DEBUGINFOD_URLS"], "")

    @patch("builtins.print")
    @patch("check_jitmove.elf_section_bytes")
    @patch("check_jitmove.elf_text_srclines")
    @patch("check_jitmove.elf_text_bytes")
    @patch("check_jitmove.check_elf")
    @patch("check_jitmove.perf_script")
    def test_save_and_compare_elfs(self, perf, _elf, text_bytes, text_srclines, sec_bytes, _print):
        with tempfile.TemporaryDirectory() as tmp:
            refs = Path(tmp) / "refs.txt"
            before_elf = Path(tmp) / "jitted-1-1.so"
            after_elf = Path(tmp) / "jitted-1-2.so"
            before_elf.write_bytes(b"a")
            after_elf.write_bytes(b"b")
            ranges = Mock()
            ranges.read_text.return_value = "pid 1\nbefore 100 120 10\nafter 100 120 20\n"
            b_key = ("1", "0.000000015", 0)
            a_key = ("1", "0.000000025", 0)
            leaves = {
                b_key: [("jitmove_spin", str(before_elf), 0x110)],
                a_key: [("jitreuse_spin", str(after_elf), 0x110)],
            }
            caller = ("jitmove_caller", "jitmove", 0x400000)
            good = {b_key: leaves[b_key] + [caller], a_key: leaves[a_key]}

            save_args = Namespace(
                reuse=True, strict=True, require_tmp=False,
                save_elfs=refs, compare_elfs=None,
                ranges=ranges, data=Path(tmp) / "jit.data", perf="perf",
            )
            perf.side_effect = [(leaves, 0), (good, 0), (good, 0)]
            self.assertTrue(check(save_args))
            self.assertEqual(
                read_elf_refs(refs),
                {"before": before_elf.resolve(), "after": after_elf.resolve()},
            )

            cmp_args = Namespace(
                reuse=True, strict=True, require_tmp=False,
                save_elfs=None, compare_elfs=refs,
                ranges=ranges, data=Path(tmp) / "jit.data", perf="perf",
            )
            # Identical .text bytes, source lines, and before unwind sections pass.
            text_bytes.side_effect = [b"\x01\x02", b"\x01\x02", b"\x03\x04", b"\x03\x04"]
            text_srclines.side_effect = [
                ("jitmove.pseudo:10", "jitmove.pseudo:11"),
                ("jitmove.pseudo:10", "jitmove.pseudo:11"),
                ("jitmove.pseudo:20", "jitmove.pseudo:21"),
                ("jitmove.pseudo:20", "jitmove.pseudo:21"),
            ]
            sec_bytes.side_effect = [b"eh", b"eh", b"hdr", b"hdr"]
            perf.side_effect = [(leaves, 0), (good, 0), (good, 0)]
            self.assertTrue(check(cmp_args))

            # Differing .eh_frame bytes on before fail.
            text_bytes.side_effect = [b"\x01\x02", b"\x01\x02", b"\x03\x04", b"\x03\x04"]
            text_srclines.side_effect = [
                ("jitmove.pseudo:10", "jitmove.pseudo:11"),
                ("jitmove.pseudo:10", "jitmove.pseudo:11"),
                ("jitmove.pseudo:20", "jitmove.pseudo:21"),
                ("jitmove.pseudo:20", "jitmove.pseudo:21"),
            ]
            sec_bytes.side_effect = [b"eh-bad", b"eh", b"hdr", b"hdr"]
            perf.side_effect = [(leaves, 0), (good, 0), (good, 0)]
            self.assertFalse(check(cmp_args))

            # Differing .text bytes fail.
            text_bytes.side_effect = [b"\x01\x02", b"\x01\x02", b"\x99\x04", b"\x03\x04"]
            text_srclines.side_effect = [
                ("jitmove.pseudo:10", "jitmove.pseudo:11"),
                ("jitmove.pseudo:10", "jitmove.pseudo:11"),
            ]
            sec_bytes.side_effect = [b"eh", b"eh", b"hdr", b"hdr"]
            perf.side_effect = [(leaves, 0), (good, 0), (good, 0)]
            self.assertFalse(check(cmp_args))

            # Identical .text bytes with shifted source lines fail.
            text_bytes.side_effect = [b"\x01\x02", b"\x01\x02", b"\x03\x04", b"\x03\x04"]
            text_srclines.side_effect = [
                ("jitmove.pseudo:10", "jitmove.pseudo:11"),
                ("jitmove.pseudo:10", "jitmove.pseudo:10"),
                ("jitmove.pseudo:20", "jitmove.pseudo:21"),
                ("jitmove.pseudo:20", "jitmove.pseudo:21"),
            ]
            sec_bytes.side_effect = [b"eh", b"eh", b"hdr", b"hdr"]
            perf.side_effect = [(leaves, 0), (good, 0), (good, 0)]
            self.assertFalse(check(cmp_args))

            # Even with strict=False, --save-elfs and --compare-elfs reject empty replays,
            # and --save-elfs must not write the manifest when checks fail.
            bad_refs = Path(tmp) / "bad-refs.txt"
            save_args.save_elfs = bad_refs
            save_args.strict = False
            perf.side_effect = [(leaves, 0), ({}, 0), ({}, 0)]
            self.assertFalse(check(save_args))
            self.assertFalse(bad_refs.exists())

            cmp_args.strict = False
            text_bytes.side_effect = [b"\x01\x02", b"\x01\x02", b"\x03\x04", b"\x03\x04"]
            text_srclines.side_effect = [
                ("jitmove.pseudo:10", "jitmove.pseudo:11"),
                ("jitmove.pseudo:10", "jitmove.pseudo:11"),
                ("jitmove.pseudo:20", "jitmove.pseudo:21"),
                ("jitmove.pseudo:20", "jitmove.pseudo:21"),
            ]
            sec_bytes.side_effect = [b"eh", b"eh", b"hdr", b"hdr"]
            perf.side_effect = [(leaves, 0), ({}, 0), ({}, 0)]
            self.assertFalse(check(cmp_args))

    def test_run_jitmove_tmp_cleans_dump_on_record_failure(self):
        script = Path(__file__).with_name("run-jitmove.sh")
        fake_pid = 999991234
        dump = Path(f"/tmp/jit-{fake_pid}.dump")
        self.addCleanup(lambda: dump.unlink(missing_ok=True))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bin").mkdir()
            (root / "tools").mkdir()
            workload = root / "bin" / "jitmove"
            workload.write_text("#!/bin/sh\nexit 0\n")
            workload.chmod(0o755)
            runner = root / "tools" / "run-jitmove.sh"
            runner.symlink_to(script)
            perf = root / "perf"
            perf.write_text(
                f"#!/bin/sh\n"
                f"echo 'pid {fake_pid}'\n"
                f": > '{dump}'\n"
                f"exit 42\n"
            )
            perf.chmod(0o755)
            env = dict(os.environ, PERF=str(perf), RECORD_PERF=str(perf), DATA=str(root / "data"))
            res = subprocess.run(["bash", str(runner), "--tmp"], env=env, capture_output=True, text=True)
            self.assertEqual(res.returncode, 42)
            self.assertFalse(dump.exists())

    @patch("builtins.print")
    @patch("sys.stderr")
    @patch("check_jitmove.check_elf")
    def test_check_rejects_losses_and_unparsed_frames(self, _elf, _stderr, _print):
        ranges = Mock()
        ranges.read_text.return_value = "pid 42\nbefore 100 120 10\nafter 100 120 20\n"
        args = Namespace(
            reuse=True, strict=False, require_tmp=False, ranges=ranges, data=Path("jit.data"), perf="perf"
        )
        before = ("1", "0.000000015", 0)
        after = ("1", "0.000000025", 0)
        other = ("1", "0.000000035", 0)
        leaves = {
            before: [("jitmove_spin", "jitted-1-1.so", 0x110)],
            after: [("jitreuse_spin", "jitted-1-2.so", 0x110)],
        }
        good = {before: leaves[before], after: leaves[after]}
        unparsed_leaves = {**leaves, other: [(UNPARSED, "garbage", 0x999)]}
        unparsed_styled = {**good, other: [(UNPARSED, "garbage", 0x999)]}

        def run_case(sampled, second_styled, *, add_loss=False):
            calls = []

            def fake_script(_perf, _data, style=None, **kwargs):
                calls.append(style)
                if style is None:
                    return sampled, 0.0
                if add_loss and style == "libdw":
                    kwargs["seen_losses"].add(("jit.data", "lost 1"))
                return (second_styled if style == "libdw" else good), 0.0

            with patch("check_jitmove.perf_script", side_effect=fake_script):
                return check(args)

        self.assertTrue(run_case(leaves, good))
        self.assertFalse(run_case(leaves, good, add_loss=True))
        self.assertFalse(run_case(unparsed_leaves, good))
        self.assertFalse(run_case(leaves, unparsed_styled))
