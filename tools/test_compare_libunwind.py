# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ReplayTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for directory in ("rust", "ref"):
            (self.root / directory).mkdir()
            (self.root / directory / "libunwind-x86_64.so.11").touch()
        self.script(
            "ldd",
            """#!/bin/sh
lib=libunwind-x86_64.so.11
echo "$lib => ${LD_LIBRARY_PATH%%:*}/$lib (0x1234)"
""",
        )
        self.script(
            "perf",
            r"""#!/usr/bin/env python3
import os
import sys
from pathlib import Path

args = sys.argv
if args[1] == "version":
    print("libunwind: [ on  ]")
    sys.exit(0)
data = args[args.index("-i") + 1]
if args[1] == "evlist":
    print("IP|CALLCHAIN" if data == "fp" else "IP|REGS_USER|STACK_USER")
    sys.exit(0)
assert args[1] == "script" and "--ns" in args and "--no-inline" in args
assert args[args.index("--symfs") + 1] == "/guest"
rust = Path(os.environ["LD_LIBRARY_PATH"].split(":")[0]).name == "rust"
raw = "--hide-call-graph" in args
assert raw or "--unwind-style=libunwind" in args
if data == "broken" and rust:
    sys.exit("unwind failed")
if data == "none":
    sys.exit(0)
for i in range(2):
    if i and data == "missing" and not raw:
        continue
    print("123 1.234567890:")
    if i and rust and data == "empty":
        continue
    print("    401000 spin (/exe)")
    if raw or data == "leaf":
        continue
    if i and rust and data == "bad":
        print("    malformed")
    ip = "401012" if i and rust and data == "ip" else "401011"
    print(f"    {ip} caller (/exe)")
""",
        )

    def script(self, name, text):
        path = self.root / name
        path.write_text(text)
        path.chmod(0o755)

    def replay(self, *files):
        return subprocess.run(
            [
                sys.executable,
                Path(__file__).with_name("compare_libunwind.py"),
                "--rust-lib",
                self.root / "rust",
                "--ref-lib",
                self.root / "ref",
                "--symfs",
                "/guest",
                *files,
            ],
            env={**os.environ, "PATH": f"{self.root}:{os.environ['PATH']}"},
            text=True,
            capture_output=True,
        )

    def test_equal_callers_and_duplicate_timestamps(self):
        result = self.replay("ok")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2 samples, 0 mismatches", result.stdout)

    def test_named_caller_ip_difference(self):
        result = self.replay("ip")
        self.assertEqual(result.returncode, 1)
        self.assertIn("occurrence 2", result.stdout)
        self.assertIn("caller 0x401012", result.stdout)
        self.assertIn("caller 0x401011", result.stdout)

    def test_both_reports_missing_same_sample(self):
        result = self.replay("missing")
        self.assertEqual(result.returncode, 1)
        self.assertIn("2 samples, 1 mismatches", result.stdout)
        self.assertIn("<missing sample>", result.stdout)

    def test_empty_chain_is_a_present_sample(self):
        result = self.replay("empty")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Rust: <empty>", result.stdout)
        self.assertIn("samples with callers Rust/C 1/2", result.stdout)

    def test_invalid_reports_fail_and_batch_continues(self):
        result = self.replay("broken", "bad", "fp", "none", "leaf", "ok")
        self.assertEqual(result.returncode, 1)
        for message in (
            "unwind failed",
            "unrecognized perf script",
            "--call-graph dwarf",
            "no recorded samples",
            "recovered no callers",
        ):
            self.assertIn(message, result.stderr)
        self.assertIn("ok: 2 samples, 0 mismatches", result.stdout)

    def test_same_library_via_symlink(self):
        library = self.root / "ref" / "libunwind-x86_64.so.11"
        library.unlink()
        library.symlink_to(self.root / "rust" / library.name)
        result = self.replay("ok")
        self.assertEqual(result.returncode, 1)
        self.assertIn("both runs load the same", result.stderr)

    def test_wrong_library_directory(self):
        self.script(
            "ldd",
            """#!/bin/sh
echo "libunwind-x86_64.so.11 => $(dirname "$0")/ref/libunwind-x86_64.so.11 (0x1234)"
""",
        )
        result = self.replay("ok")
        self.assertEqual(result.returncode, 1)
        self.assertIn("expected", result.stderr)


if __name__ == "__main__":
    unittest.main()
