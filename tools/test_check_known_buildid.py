# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_known_buildid import (
    DEFAULT_BINARIES,
    main,
    parse_args,
    read_build_id,
    recorded_id,
    recorded_ips,
    require_unwinders,
    resolve_cli_argv,
    run,
)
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
            self.assertTrue(main([]))
            self.assertEqual(run.call_args.args[2], list(DEFAULT_BINARIES))
            self.assertEqual(list(root.iterdir()), [])
            run.side_effect = ValueError("failed replay")
            with self.assertRaisesRegex(ValueError, "failed replay"):
                main([])
            self.assertEqual(list(root.iterdir()), [])
            run.side_effect = None
            os.environ["KEEP_DATA"] = "1"
            with patch("builtins.print"):
                main(["--binary", "bin/custom"])
            self.assertEqual(run.call_args.args[2], ["bin/custom"])
            self.assertEqual(list(root.iterdir()), [run.call_args.args[1]])

    def test_parse_args_defaults_and_override(self):
        self.assertEqual(parse_args([]).binaries, list(DEFAULT_BINARIES))
        self.assertEqual(
            parse_args(["--binary", "a", "--binary", "b"]).binaries,
            ["a", "b"],
        )
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp)
            self.assertEqual(resolve_cli_argv([], cwd), [])
            self.assertEqual(
                resolve_cli_argv(["--binary", "./custom", "--binary=/abs/bin", "--binary=rel/b"], cwd),
                ["--binary", str((cwd / "custom").resolve()), "--binary=/abs/bin", f"--binary={(cwd / 'rel/b').resolve()}"],
            )

    @patch("check_known_buildid.subprocess.check_output")
    def test_read_build_id_accepts_20_and_32_bytes(self, output):
        id20 = "0123456789abcdef" * 2 + "01234567"
        id32 = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
        for bid in (id20, id32):
            output.return_value = f"    Build ID: {bid}\n"
            self.assertEqual(read_build_id("exe"), bid)
        for bad in ("    Build ID: 0123\n", f"    Build ID: {id20}a\n", "no note\n"):
            output.return_value = bad
            with self.assertRaises(ValueError):
                read_build_id("exe")

    def test_exact_path_and_id(self):
        path = "/data/my workload"
        prefix = "11223344556677889900"
        id32 = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
        for bid in ("", prefix, prefix + "aabbccddeeff12345678", id32):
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
                exe = str(directory / "00-frame-lld-near" / "workload")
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
                    return run("perf", directory, ("bin/frame-lld-near",))

        self.assertTrue(run_case(good_styled))
        self.assertFalse(run_case(good_styled, add_loss=True))
        self.assertFalse(run_case(unparsed_styled))

        # Two distinct binaries sharing the same basename and ID prefix stay isolated.
        bid1 = "00" + "11" * 19
        bid2 = "00" + "22" * 19
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            exe0 = str(directory / "00-workload" / "workload")
            exe1 = str(directory / "01-workload" / "workload")
            _copy.side_effect = fake_copy
            check_output.side_effect = [
                f"    Build ID: {bid1}\n",
                f"{'':40} {exe0}\n",
                f"{bid1} {exe0}\n",
                f"{bid1} {exe0}\n",
                f"    Build ID: {bid2}\n",
                f"{'':40} {exe1}\n",
                f"{bid2} {exe1}\n",
                f"{bid2} {exe1}\n",
            ]

            def fake_script_pair(_perf, _data, style=None, **_kwargs):
                return (raw_samples if style is None else good_styled), 0.0

            with patch("check_known_buildid.perf_script", side_effect=fake_script_pair):
                self.assertTrue(run("perf", directory, ("/a/workload", "/b/workload")))
