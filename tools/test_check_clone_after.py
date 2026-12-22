# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_clone_after import check, read_expected
from compare import UNPARSED


class CheckCloneAfterTest(unittest.TestCase):
    def write_expected(self, tmp, text):
        path = Path(tmp) / "expected.txt"
        path.write_text(text, encoding="utf-8")
        return path

    def test_rejects_malformed_expected(self):
        for bad in (
            "",
            "parent 10\nshared 0x401200\n",
            "parent 10\nchild 11\n",
            "parent 10\nshared 0x0\nchild 11\n",
            "parent 10\nshared zz\nchild 11\n",
            "parent 10\nshared 0x401200\nchild 10\n",
            "parent 10\nshared 0x401200\nchild 11\nchild 11\n",
            "parent 10\nshared 0x401200\nchild 11\nextra 1 2\n",
        ):
            with tempfile.TemporaryDirectory() as tmp, self.subTest(bad=bad):
                path = self.write_expected(tmp, bad)
                with self.assertRaises(ValueError):
                    read_expected(path)

    @patch("builtins.print")
    @patch("check_clone_after.perf_script")
    def test_checks_parent_callers_and_child_bounded_stop(self, perf, _print):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_expected(tmp, "parent 10\nshared 0x401200\nchild 11\nchild 12\n")
            p1, p2 = ("10", "1.0", 0), ("10", "1.2", 0)
            c1, c2 = ("11", "1.1", 0), ("12", "1.3", 0)
            sampled = {
                p1: [("cfi_clone_after", "/tmp/clone-after", 0x401200)],
                p2: [("cfi_clone_after", "/tmp/clone-after", 0x401200)],
                c1: [("cfi_clone_after", "/tmp/clone-after", 0x401200)],
                c2: [("cfi_clone_after", "/tmp/clone-after", 0x401200)],
            }
            parent_chain = [
                ("cfi_clone_after", "/tmp/clone-after", 0x401200),
                ("clone_caller", "/tmp/clone-after", 0x401100),
                ("main", "/tmp/clone-after", 0x401080),
            ]
            child_chain = [("cfi_clone_after", "/tmp/clone-after", 0x401200)]
            good = {p1: parent_chain, p2: parent_chain, c1: child_chain, c2: child_chain}

            perf.side_effect = [(sampled, 0), (good, 0), (good, 0)]
            self.assertTrue(check("perf", Path("perf.data"), path))

            # Clean startup tail after main passes (including stripped libc frames);
            # unknown non-libc, duplicate, or bogus tail fails.
            with_start = {
                **good,
                p1: [
                    *parent_chain,
                    ("__libc_start_call_main", "/lib/libc.so.6", 0x1),
                    ("__libc_start_main@@GLIBC_2.34", "/lib/libc.so.6", 0x2),
                    ("_start", "/tmp/clone-after", 0x3),
                ],
            }
            perf.side_effect = [(sampled, 0), (with_start, 0), (good, 0)]
            self.assertTrue(check("perf", Path("perf.data"), path))
            with_stripped_libc = {
                **good,
                p1: [
                    *parent_chain,
                    ("[unknown]", "/usr/lib/x86_64-linux-gnu/libc.so.6", 0x1),
                    ("__libc_start_main", "/usr/lib/x86_64-linux-gnu/libc.so.6", 0x2),
                    ("_start", "/tmp/clone-after", 0x3),
                ],
            }
            perf.side_effect = [(sampled, 0), (with_stripped_libc, 0), (good, 0)]
            self.assertTrue(check("perf", Path("perf.data"), path))
            for bad_tail in (
                [("[unknown]", "[unknown]", 0x11223344)],
                [("[unknown]", "[unknown]", 0x1), ("_start", "/tmp/clone-after", 0x3)],
                [("[unknown]", "/tmp/clone-after", 0x1), ("_start", "/tmp/clone-after", 0x3)],
                [("bogus_libc_fn", "/lib/libc.so.6", 0x1), ("_start", "/tmp/clone-after", 0x3)],
                [("bogus_tail", "/tmp/clone-after", 0x3)],
                [("clone_caller", "/tmp/clone-after", 0x4), ("_start", "/tmp/clone-after", 0x3)],
                [("clone", "/lib/libc.so.6", 0x5)],
                [("start_thread", "/lib/libc.so.6", 0x6)],
            ):
                with self.subTest(bad_tail=bad_tail):
                    bad = {**good, p1: [*parent_chain, *bad_tail]}
                    perf.side_effect = [(sampled, 0), (bad, 0), (good, 0)]
                    self.assertFalse(check("perf", Path("perf.data"), path))

            # Poison word read in child must fail.
            poison = {**good, c1: [*child_chain, ("[unknown]", "[unknown]", 0x11223344)]}
            perf.side_effect = [(sampled, 0), (poison, 0), (good, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))

            # Empty child chain must fail.
            empty_child = {**good, c2: []}
            perf.side_effect = [(sampled, 0), (good, 0), (empty_child, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))

            # Missing parent caller must fail.
            bad_parent = {**good, p1: [parent_chain[0], parent_chain[2]]}
            perf.side_effect = [(sampled, 0), (bad_parent, 0), (good, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))

            # Missing/extra sample keys and unparsed frames fail.
            perf.side_effect = [(sampled, 0), ({p1: parent_chain, p2: parent_chain, c1: child_chain}, 0), (good, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))
            unparsed = {**good, c1: [(UNPARSED, "bad", 0x1)]}
            perf.side_effect = [(sampled, 0), (good, 0), (unparsed, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))

            # Wrong sampled IP fails.
            bad_ip = {**sampled, c1: [("cfi_clone_after", "/tmp/clone-after", 0x401204)]}
            perf.side_effect = [(bad_ip, 0), (good, 0), (good, 0)]
            self.assertFalse(check("perf", Path("perf.data"), path))


if __name__ == "__main__":
    unittest.main()
