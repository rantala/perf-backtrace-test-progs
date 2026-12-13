# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from memcheck import parse_sanitizer


class MemcheckTest(unittest.TestCase):
    def test_explicit_logdir_ignores_reports_from_earlier_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            stale = Path(tmp) / "old.libdw.san.123"
            stale.write_text("old.c:12:5: runtime error: signed integer overflow\n")
            out = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("memcheck.py")),
                    "--perf",
                    "/bin/true",
                    "--logdir",
                    tmp,
                    "new.data",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertIn("0 distinct reports", out.stdout)
            self.assertTrue(stale.is_file())

    def test_parse_sanitizer_with_frames(self):
        text = (
            "==12==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1\n"
            "READ of size 8 at 0x1 thread T0\n"
            "    #0 0x401000 in unwind_entry /src/unwind.c:42:3\n"
            "    #1 0x401020 in main /src/perf.c:10:1\n"
            "\n"
        )
        self.assertEqual(
            list(parse_sanitizer(text)),
            [
                (
                    "heap-buffer-overflow",
                    [
                        ("unwind_entry", "/src/unwind.c:42:3"),
                        ("main", "/src/perf.c:10:1"),
                    ],
                )
            ],
        )

    def test_parse_sanitizer_without_frames_not_dropped(self):
        text = (
            "unwind.c:12:5: runtime error: signed integer overflow: 1 + 2\n"
            "unwind.c:20:3: runtime error: shift exponent 64 is too large\n"
        )
        self.assertEqual(
            list(parse_sanitizer(text)),
            [
                ("ub: signed integer overflow: N + N", []),
                ("ub: shift exponent N is too large", []),
            ],
        )

    def test_libunwind_dir_and_symfs_passed_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            libdir = root / "lu"
            libdir.mkdir()
            (libdir / "libunwind-x86_64.so.11").touch()
            record = root / "seen.txt"
            fake_perf = root / "perf"
            fake_perf.write_text(
                "#!/usr/bin/env python3\n"
                "import os, sys\n"
                f"with open({str(record)!r}, 'a') as f:\n"
                "    cfg = open(os.environ['PERF_CONFIG']).read()\n"
                "    style = 'libunwind' if 'libunwind' in cfg else 'libdw'\n"
                "    f.write(f\"{style}|{os.environ.get('LD_LIBRARY_PATH', '')}|{' '.join(sys.argv[1:])}\\n\")\n"
            )
            fake_perf.chmod(0o755)
            out = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("memcheck.py")),
                    "--perf",
                    str(fake_perf),
                    "--libunwind-dir",
                    str(libdir),
                    "--symfs",
                    "/guest",
                    "-j",
                    "1",
                    "sample.data",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            lines = dict(line.split("|", 1) for line in record.read_text().splitlines())
            self.assertTrue(lines["libunwind"].startswith(str(libdir.resolve())))
            self.assertIn("--symfs /guest", lines["libunwind"])
            self.assertIn("--symfs /guest", lines["libdw"])


if __name__ == "__main__":
    unittest.main()
