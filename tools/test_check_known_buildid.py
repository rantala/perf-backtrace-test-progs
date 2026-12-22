# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_known_buildid import main, recorded_id, recorded_ips, require_unwinders, run
from compare import UNPARSED


class KnownBuildIdTest(unittest.TestCase):
    @patch("check_known_buildid.subprocess.check_output")
    def test_require_both_replay_backends(self, output):
        both = "  libunwind: [ on  ]\n  libdw-dwarf-unwind: [ on  ]\n"
        output.return_value = both
        require_unwinders("perf")
        for backend in ("libunwind", "libdw-dwarf-unwind"):
            output.return_value = both.replace(f"{backend}: [ on  ]", f"{backend}: [ OFF ]")
            with self.assertRaisesRegex(ValueError, backend):
                require_unwinders("perf")

    @patch("check_known_buildid.require_unwinders")
    @patch("check_known_buildid.run")
    def test_cleanup_and_explicit_retention(self, run, _require):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, DATA=tmp, KEEP_DATA=""):
            root = Path(tmp)
            run.return_value = True
            self.assertTrue(main())
            self.assertEqual(list(root.iterdir()), [])
            run.side_effect = ValueError("failed replay")
            with self.assertRaisesRegex(ValueError, "failed replay"):
                main()
            self.assertEqual(list(root.iterdir()), [])
            run.side_effect = None
            os.environ["KEEP_DATA"] = "1"
            with patch("builtins.print"):
                main()
            self.assertEqual(list(root.iterdir()), [run.call_args.args[1]])

    def test_exact_path_and_id(self):
        path = "/data/my workload"
        prefix = "11223344556677889900"
        for bid in ("", prefix, prefix + "aabbccddeeff12345678"):
            output = f"{bid:40} {path}\n{prefix} {path}.old\n"
            self.assertEqual(recorded_id(output, path), bid)
        for output in ("", f"  {path}\n  {path}\n"):
            with self.assertRaises(ValueError):
                recorded_id(output, path)

    def test_compare_ips_independent_of_symbol_resolution(self):
        key = ("1", "1.5", 0)
        other = ("1", "1.5", 1)
        raw = {key: [("[unknown]", "app", 10)], other: [("[unknown]", "app", 11)]}
        known = {key: [("spin", "app", 10)], other: [("spin", "app", 11)]}
        self.assertEqual(recorded_ips(raw), recorded_ips(known))
        for bad in ({}, {key: []}, {key: known[key] * 2}, {key: [(UNPARSED, "garbage", 10)]}):
            with self.assertRaises(ValueError):
                recorded_ips(bad)
        self.assertNotEqual(recorded_ips(raw), recorded_ips({key: known[key]}))
        self.assertNotEqual(recorded_ips(raw), recorded_ips({key: known[other], other: known[key]}))

    @patch("builtins.print")
    @patch("check_known_buildid.subprocess.run")
    @patch("check_known_buildid.subprocess.check_output")
    @patch("check_known_buildid.function_ranges", return_value={"spin": (0x100, 0x120)})
    @patch("check_known_buildid.shutil.copy2")
    def test_run_rejects_losses_and_unparsed_frames(
        self, _copy, _ranges, check_output, _subproc_run, _print,
    ):
        bid = "0123456789abcdef" * 2 + "01234567"
        k_spin = ("1", "1.0", 0)
        k_other = ("1", "2.0", 0)
        raw_samples = {
            k_spin: [("[unknown]", "app", 0x110)],
            k_other: [("[unknown]", "app", 0x200)],
        }
        good_chain = [("spin", "app", 0x110), ("middle", "app", 0x200), ("_start", "app", 0x300)]
        good_styled = {k_spin: good_chain, k_other: [("other", "app", 0x200)]}
        unparsed_styled = {k_spin: good_chain, k_other: [(UNPARSED, "garbage", 0x200)]}

        def fake_copy(_src, dst):
            Path(dst).write_bytes(b"")

        def run_case(styled_second, *, add_loss=False):
            with tempfile.TemporaryDirectory() as tmp:
                directory = Path(tmp)
                exe = str(directory / "workload")
                _copy.side_effect = fake_copy
                check_output.side_effect = [
                    f"    Build ID: {bid}\n",
                    f"{'':40} {exe}\n",
                    f"{bid} {exe}\n",
                    f"{bid} {exe}\n",
                ]

                def fake_script(_perf, _data, style=None, **kwargs):
                    if style is None:
                        return raw_samples, 0.0
                    if add_loss and style == "libdw":
                        kwargs["seen_losses"].add(("disk.data", "lost 1"))
                    return styled_second if style == "libdw" else good_styled, 0.0

                with patch("check_known_buildid.perf_script", side_effect=fake_script):
                    return run("perf", directory)

        self.assertTrue(run_case(good_styled))
        self.assertFalse(run_case(good_styled, add_loss=True))
        self.assertFalse(run_case(unparsed_styled))
