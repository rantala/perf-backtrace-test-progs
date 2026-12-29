# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class MakefileTest(unittest.TestCase):
    def make_q(self, bin_dir, target, *extra):
        return subprocess.run(
            ["make", "-q", f"BIN={bin_dir}", *extra, f"{bin_dir}/{target}"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )

    @staticmethod
    def touch_future(path, mtime):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        os.utime(path, (mtime, mtime))

    def test_deleting_debug_sidecar_marks_grouped_targets_out_of_date(self):
        cases = (
            (
                "c-gcc-O2-debugframe-split",
                ("c-gcc-O2-debugframe-split", "c-gcc-O2-debugframe-split.debug",
                 "libwork-gcc-O2-debugframe-split.so", "libwork-gcc-O2-debugframe-split.so.debug"),
                ("c-gcc-O2-debugframe-split.debug", "libwork-gcc-O2-debugframe-split.so.debug"),
                (),
            ),
            (
                "c-gcc-O2-debugframe-split-m32",
                ("c-gcc-O2-debugframe-split-m32", "c-gcc-O2-debugframe-split-m32.debug",
                 "libwork-gcc-O2-debugframe-split-m32.so", "libwork-gcc-O2-debugframe-split-m32.so.debug"),
                ("c-gcc-O2-debugframe-split-m32.debug", "libwork-gcc-O2-debugframe-split-m32.so.debug"),
                (),
            ),
            (
                "c-aarch64-O2-debugframe-split",
                ("c-aarch64-O2-debugframe-split", "c-aarch64-O2-debugframe-split.debug",
                 "libwork-aarch64-O2-debugframe-split.so", "libwork-aarch64-O2-debugframe-split.so.debug"),
                ("c-aarch64-O2-debugframe-split.debug", "libwork-aarch64-O2-debugframe-split.so.debug"),
                (),
            ),
            (
                "cfi-expr-edge-split",
                ("cfi-expr-edge-split", "cfi-expr-edge-split.debug"),
                ("cfi-expr-edge-split.debug",),
                (),
            ),
            (
                "cfi-debug-bridge-side",
                ("cfi-debug-bridge-side", "cfi-debug-bridge-side.debug"),
                ("cfi-debug-bridge-side.debug",),
                ("-o", "{BIN}/cfi-debug-bridge-both"),
            ),
        )
        for target, outputs, victims, extra in cases:
            with self.subTest(target=target), tempfile.TemporaryDirectory() as tmp:
                bin_dir = Path(tmp)
                resolved_extra = tuple(arg.format(BIN=bin_dir) for arg in extra)
                mtime = time.time() + 60
                for name in outputs:
                    self.touch_future(bin_dir / name, mtime)
                self.assertEqual(self.make_q(bin_dir, target, *resolved_extra).returncode, 0)
                for victim in victims:
                    (bin_dir / victim).unlink()
                    self.assertEqual(self.make_q(bin_dir, target, *resolved_extra).returncode, 1)
                    self.touch_future(bin_dir / victim, mtime)

    def test_deleting_eh_split_phdr_symmap_marks_group_out_of_date(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = time.time()
            for rel in ("tools/retag_build_id.py", "tools/sstrip.py"):
                self.touch_future(root / rel, now - 10)
            outputs = (
                root / "bin" / "eh-split-phdr-control",
                root / "bin" / "eh-split-phdr-sstrip",
                root / "build" / "frame" / "eh-split-phdr-sstrip.syms.json",
            )
            for path in outputs:
                self.touch_future(path, now)

            def make_q():
                return subprocess.run(
                    ["make", "-q", "-f", str(ROOT / "Makefile"), "bin/eh-split-phdr-sstrip"],
                    cwd=root,
                    capture_output=True,
                    text=True,
                )

            self.assertEqual(make_q().returncode, 0)
            for victim in outputs[1:]:
                victim.unlink()
                self.assertEqual(make_q().returncode, 1)
                self.touch_future(victim, now)

    def test_toolchain_cases_includes_mold_fixtures(self):
        res = subprocess.run(
            ["make", "-pn", "toolchain-cases"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        line = next(ln for ln in res.stdout.splitlines() if ln.startswith("toolchain-cases:"))
        deps = set(line.split()[1:])
        for name in (
            "bin/compact-mold-control",
            "bin/compact-mold-compact",
            "bin/compact-mold-split",
            "bin/compact-mold-compact-split",
            "bin/compact-mold-split.dbg",
            "bin/compact-mold-compact-split.dbg",
            "bin/uprobe-workload-mold",
            "bin/c-gcc-O2-xonly-mold",
            "bin/eh-mold-empty-fde",
        ):
            self.assertIn(name, deps)


if __name__ == "__main__":
    unittest.main()
