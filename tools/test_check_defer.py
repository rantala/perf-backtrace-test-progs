# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from check_defer import recorded_mode, summarize


class CheckDeferTest(unittest.TestCase):
    def test_recorded_modes(self):
        attrs = "sample_type: IP|TID|TIME|CALLCHAIN|PERIOD"
        self.assertEqual(recorded_mode(attrs), "fp")
        self.assertEqual(recorded_mode(attrs + "|REGS_USER|STACK_USER"), "dwarf")
        self.assertEqual(recorded_mode(attrs + ", defer_callchain: 1"), "fp,defer")
        self.assertEqual(recorded_mode("sample_type: IP|TID|TIME"), "no callchain")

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
