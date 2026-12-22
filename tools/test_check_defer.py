# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_cases import spin_fp_ranges
from check_defer import (
    check_callers,
    check_deferred,
    deferred_records,
    fp_spin_keys,
    read_samples,
    recorded_mode,
    report,
    summarize,
)
from compare import UNPARSED


class CheckDeferTest(unittest.TestCase):
    def test_recorded_modes(self):
        attrs = "sample_type: IP|TID|TIME|CALLCHAIN|PERIOD"
        self.assertEqual(recorded_mode(attrs), "fp")
        self.assertEqual(recorded_mode(attrs + "|REGS_USER|STACK_USER"), "dwarf")
        self.assertEqual(recorded_mode(attrs + ", defer_callchain: 1"), "fp,defer")
        self.assertEqual(recorded_mode("sample_type: IP|TID|TIME"), "no callchain")

    @patch.dict(os.environ, PERF_CONFIG="user-config", DEBUGINFOD_URLS="user-server")
    def test_deferred_records_are_required_only_in_deferred_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / "perf"
            perf.write_text("""#!/bin/sh
test "$PERF_CONFIG" = /dev/null && test "$DEBUGINFOD_URLS" = "" || exit 1
echo '.....  0: fffffffffffffd80 (PERF_CONTEXT_USER_DEFERRED)'
echo '123 0x7c8 [0xf0]: PERF_RECORD_CALLCHAIN_DEFERRED(IP, 0x2): 123/123: 0x2100000003'
""")
            perf.chmod(0o755)
            self.assertEqual(deferred_records(perf, "data"), 1)
        for mode in ("dwarf", "fp", "fp,defer"):
            check_deferred(mode, int(mode == "fp,defer"))
            with self.assertRaisesRegex(ValueError, "PERF_RECORD_CALLCHAIN_DEFERRED"):
                check_deferred(mode, int(mode != "fp,defer"))

    @patch("builtins.print")
    def test_dwarf_counts_every_recorded_spin(self, _print):
        names = ("spin", "shlib_cb", "lib_inner", "lib_outer", "scenario_shlib", "main", "_start")
        chain = [(name, "app", None) for name in names]
        ips = {1: chain[:1], 2: chain[:1]}
        check_callers("dwarf/libunwind", ips, {1: chain, 2: chain})
        for bad in ({1: chain}, {1: chain, 2: []}, {1: chain, 2: chain[:2] + chain[3:]}):
            with self.assertRaises(ValueError):
                check_callers("dwarf/libdw", ips, bad)
        with self.assertRaises(ValueError):
            check_callers("fp", {1: chain[1:2]}, {1: chain})

    @patch("check_cases.function_ranges", return_value={"spin": (100, 120)})
    @patch("check_cases.frame_tables")
    def test_frame_pointer_ranges_include_second_epilogue(self, tables, _symbols):
        self.addCleanup(spin_fp_ranges.cache_clear)
        tables.return_value = [(100, 120, ["CFA", "rbp"], [
            (100, ["rsp+8", "u"]), (101, ["rsp+16", "c-16"]),
            (104, ["rbp+16", "c-16"]), (110, ["rsp+8", "c-16"]),
            (112, ["rbp+16", "c-16"]), (119, ["rsp+8", "c-16"]),
        ])]
        self.assertEqual(spin_fp_ranges("app"), (20, [range(4, 10), range(12, 19)]))
        tables.return_value = [(100, 120, [], [])]
        with self.assertRaisesRegex(ValueError, "no frame-pointer range"):
            spin_fp_ranges("frameless")

    @patch("builtins.print")
    @patch("check_defer.spin_fp_ranges", return_value=(158, [range(4, 157)]))
    def test_fp_excludes_only_samples_without_a_live_frame(self, _ranges, _print):
        names = ("spin", "shlib_cb", "lib_inner", "lib_outer", "scenario_shlib", "main")
        chain = [(name, "app", None) for name in names]
        short = chain[:1] + chain[2:]
        ips = {i: [(f"spin+{i:#x}", "app", None)] for i in (0, 1, 4, 156, 157)}
        chains = {i: chain if i in (4, 156) else short for i in ips}
        for mode in ("fp", "fp,defer"):
            check_callers(mode, ips, chains)
            for i, bad in ((4, short), (156, [])):
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    check_callers(mode, ips, {**chains, i: bad})
            with self.assertRaisesRegex(ValueError, "incomplete"):
                check_callers(mode, {0: ips[0]}, {0: short})
            with self.assertRaisesRegex(ValueError, "invalid spin offset"):
                check_callers(mode, {1: [("spin+0x9e", "app", None)]}, {1: chain})
        with self.assertRaisesRegex(ValueError, "expected one sample IP"):
            fp_spin_keys("fp", {1: []})

    def test_incomplete_and_empty_chains_contribute_to_rates(self):
        leaf = ("leaf", "app", None)
        caller = ("caller", "app", None)
        root = ("_start", "app", None)
        samples = {1: [leaf, caller, root], 2: [leaf, caller], 3: [leaf], 4: []}
        self.assertEqual(summarize(samples), (4, 1.5, 50.0, 25.0))

    def test_interrupted_recording_invalidates_previous_set(self):
        script = Path(__file__).with_name("run-defer.sh")
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "defer"
            directory.mkdir()
            (directory / "prog.complete").touch()
            perf = Path(tmp) / "perf"
            perf.write_text("""#!/bin/sh
case "$*" in
    *--call-graph\\ dwarf,*) exit 0 ;;
    *) exit 42 ;;
esac
""")
            perf.chmod(0o755)
            env = dict(os.environ, DATA=tmp, RECORD_PERF=str(perf), PERF=str(perf), NORECORD="")
            failed = subprocess.run([script, "prog"], env=env)
            self.assertEqual(failed.returncode, 42)
            replay = subprocess.run(
                [script, "prog"], env=dict(env, NORECORD="1"), capture_output=True, text=True
            )
            self.assertEqual(replay.returncode, 1)
            self.assertIn("incomplete recording set", replay.stderr)

    def test_no_user_frames(self):
        for samples in ({}, {1: []}):
            with self.assertRaisesRegex(ValueError, "no user frames"):
                summarize(samples)

    @patch("builtins.print")
    def test_unparsed_frames_rejected_in_summarize_and_check_callers(self, _print):
        with self.assertRaisesRegex(ValueError, "<unparsed>"):
            summarize({1: [(UNPARSED, "garbage", 0x401000)]})
        names = ("spin", "shlib_cb", "lib_inner", "lib_outer", "scenario_shlib", "main", "_start")
        chain = [(name, "app", None) for name in names]
        sampled = {1: chain[:1], 2: [("other", "app", None)]}
        chains = {1: chain, 2: [(UNPARSED, "garbage", 0x401200)]}
        with self.assertRaisesRegex(ValueError, "<unparsed>"):
            check_callers("dwarf/libdw", sampled, chains)

    @patch("check_defer.subprocess.run")
    @patch("sys.stderr")
    def test_read_samples_tracks_losses_and_checks_returncode(self, _stderr, mock_run):
        mock_run.return_value = subprocess.CompletedProcess(
            args=["perf"],
            returncode=0,
            stdout="1 1.0:\n    401000 spin (app)\n",
            stderr="Warning: Processed 2 samples and lost 50.00%!\n",
        )
        seen = set()
        samples = read_samples("perf", "fp.data", seen_losses=seen)
        self.assertEqual(len(samples), 1)
        self.assertEqual(len(seen), 1)
        mock_run.return_value = subprocess.CompletedProcess(
            args=["perf"], returncode=1, stdout="", stderr="boom",
        )
        with self.assertRaisesRegex(RuntimeError, "boom"):
            read_samples("perf", "fp.data", seen_losses=seen)

    @patch("builtins.print")
    def test_report_rejects_losses_and_unparsed_in_default_mode(self, _print):
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "prog"
            Path(f"{prefix}.complete").touch()
            attrs_by_mode = {
                "dwarf": "sample_type: IP|TID|TIME|REGS_USER|STACK_USER",
                "fp": "sample_type: IP|TID|TIME|CALLCHAIN",
                "fp,defer": "sample_type: IP|TID|TIME|CALLCHAIN, defer_callchain: 1",
            }
            good = {("1", "1.0", 0): [("spin", "app", None), ("main", "app", None)]}
            c_shlib_chain = [
                (name, "app", None)
                for name in ("spin", "shlib_cb", "lib_inner", "lib_outer", "scenario_shlib", "main")
            ]
            full = {("1", "1.0", 0): c_shlib_chain}
            sampled_ip = {("1", "1.0", 0): [("spin", "app", None)]}
            unparsed = {("1", "1.0", 0): [(UNPARSED, "garbage", 0x401000)]}

            def run_report(*, loss_mode=None, unparsed_mode=None, scenario=None):
                def fake_evlist(cmd, env=None, text=True):
                    data = cmd[cmd.index("-i") + 1]
                    for mode, attrs in attrs_by_mode.items():
                        if data.endswith(f".{mode}.data"):
                            return attrs
                    raise AssertionError(data)

                def fake_deferred(_perf, data):
                    return 1 if data.endswith(".fp,defer.data") else 0

                def fake_read(_perf, data, *, offsets=False, seen_losses=None):
                    if loss_mode == "fp" and data.endswith(".fp.data"):
                        seen_losses.add((data, "lost 1"))
                    if unparsed_mode == "fp" and data.endswith(".fp.data"):
                        return unparsed
                    return sampled_ip if offsets else (full if scenario else good)

                def fake_script(_perf, data, style=None, *, no_inline=False, seen_losses=None):
                    if style is None:
                        return sampled_ip, 0.0
                    if loss_mode == "dwarf" and style == "libdw":
                        seen_losses.add((data, "lost 1"))
                    return (full if scenario else good), 0.0

                with (
                    patch("check_defer.subprocess.check_output", side_effect=fake_evlist),
                    patch("check_defer.deferred_records", side_effect=fake_deferred),
                    patch("check_defer.read_samples", side_effect=fake_read),
                    patch("check_defer.perf_script", side_effect=fake_script),
                ):
                    report("perf", str(prefix), scenario=scenario)

            run_report()
            with self.assertRaisesRegex(ValueError, "lost samples"):
                run_report(loss_mode="fp")
            with self.assertRaisesRegex(ValueError, "lost samples"):
                run_report(loss_mode="dwarf", scenario="c_shlib")
            with self.assertRaisesRegex(ValueError, "<unparsed>"):
                run_report(unparsed_mode="fp")
