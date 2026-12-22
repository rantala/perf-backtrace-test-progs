# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_addr2line import parse_srcline_script
from check_dwp import (
    check_dwp_pair,
    dwo_paths,
    main,
    parse_symfs,
    recorded_build_id,
    resolve_symfs_path,
    verify_dwp_artifacts,
)


def sample_output(dso):
    return f"""\
123 1.000000001:
\t    555500001183 dwp_leaf ({dso})
  gcc_unit.c:15
\t    5555000011c9 dwp_inline_inner
  clang_inline.h:15 (inlined)
\t    5555000011c9 dwp_inline_outer
  clang_inline.h:21 (inlined)
\t    5555000011c9 dwp_clang_caller ({dso})
  clang_unit.c:23
\t    555500001239 main ({dso})
  clang_unit.c:44
"""


GOOD_LOOSE = sample_output("/tmp/dwp-mixed-loose")
GOOD_DWP = sample_output("/tmp/dwp-mixed")
WRONG_FILE_OUTPUT = GOOD_DWP.replace("clang_inline.h:15 (inlined)", "gcc_unit.c:15 (inlined)")
WRONG_LINE_OUTPUT = GOOD_DWP.replace("clang_inline.h:21 (inlined)", "clang_inline.h:22 (inlined)")
WRONG_LEAF_LINE_OUTPUT = GOOD_DWP.replace("gcc_unit.c:15", "gcc_unit.c:16")
ZERO_LINE_OUTPUT = GOOD_DWP.replace("clang_inline.h:15 (inlined)", "clang_inline.h:0 (inlined)")
UNPARSED_OUTPUT = GOOD_DWP.replace("clang_inline.h:15 (inlined)", "clang_inline.h:15")


class CheckDwpTest(unittest.TestCase):
    @patch("builtins.print")
    def test_compares_dwp_against_loose_control(self, _print):
        key = ("123", "1.000000001", 0)
        loose_sampled = {key: [("dwp_leaf", "/tmp/dwp-mixed-loose", 0x555500001183)]}
        dwp_sampled = {key: [("dwp_leaf", "/tmp/dwp-mixed", 0x555500001183)]}
        loose_good = parse_srcline_script(GOOD_LOOSE)
        dwp_good = parse_srcline_script(GOOD_DWP)
        self.assertTrue(check_dwp_pair("llvm", loose_sampled, loose_good, dwp_sampled, dwp_good))

        # Identical leaf DSOs (e.g. same recording passed twice) must fail.
        self.assertFalse(check_dwp_pair("llvm", loose_sampled, loose_good, loose_sampled, loose_good))

        # Full paths from a different build directory still normalize by basename.
        abs_good = parse_srcline_script(
            GOOD_DWP.replace("gcc_unit.c:", "/src/dwp/gcc_unit.c:")
            .replace("clang_inline.h:", "/src/dwp/clang_inline.h:")
            .replace("clang_unit.c:", "/src/dwp/clang_unit.c:")
        )
        self.assertTrue(check_dwp_pair("llvm", loose_sampled, loose_good, dwp_sampled, abs_good))

        # Wrong source file, wrong Clang or GCC leaf line, line 0, or unparsed frame must fail.
        for bad_text in (
            WRONG_FILE_OUTPUT,
            WRONG_LINE_OUTPUT,
            WRONG_LEAF_LINE_OUTPUT,
            ZERO_LINE_OUTPUT,
            UNPARSED_OUTPUT,
        ):
            with self.subTest(bad_text=bad_text):
                bad = parse_srcline_script(bad_text)
                self.assertFalse(check_dwp_pair("llvm", loose_sampled, loose_good, dwp_sampled, bad))

        # Missing or extra sample keys fail.
        self.assertFalse(check_dwp_pair("llvm", loose_sampled, loose_good, dwp_sampled, {}))
        extra = {**dwp_good, ("123", "1.000000002", 0): []}
        self.assertFalse(check_dwp_pair("llvm", loose_sampled, loose_good, dwp_sampled, extra))
        self.assertFalse(check_dwp_pair("llvm", loose_sampled, {**loose_good, ("123", "1.000000002", 0): []}, dwp_sampled, dwp_good))

        # Zero qualifying samples fail.
        self.assertFalse(check_dwp_pair("llvm", {}, loose_good, dwp_sampled, dwp_good))
        self.assertFalse(check_dwp_pair("llvm", loose_sampled, loose_good, {}, dwp_good))

    def test_failed_loose_control_marks_package_untested(self):
        key = ("123", "1.000000001", 0)
        loose_sampled = {key: [("dwp_leaf", "/tmp/dwp-mixed-loose", 0x555500001183)]}
        dwp_sampled = {key: [("dwp_leaf", "/tmp/dwp-mixed", 0x555500001183)]}
        bad_loose = parse_srcline_script(GOOD_LOOSE.replace("clang_inline.h:15 (inlined)", "clang_inline.h:0 (inlined)"))
        dwp_good = parse_srcline_script(GOOD_DWP)
        with patch("builtins.print") as mock_print:
            self.assertFalse(check_dwp_pair("libdw", loose_sampled, bad_loose, dwp_sampled, dwp_good))
        self.assertTrue(any("package comparison untested" in " ".join(map(str, call.args)) for call in mock_print.call_args_list))

    def test_verify_dwp_artifacts_rejects_packaged_loose_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dwp_bin = root / "dwp-mixed"
            loose_bin = root / "dwp-mixed-loose"
            dwp_bin.write_bytes(b"")
            loose_bin.write_bytes(b"")
            (root / "dwp-mixed.dwp").write_bytes(b"")
            (root / "dwp-mixed-loose.dwp").write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "unexpected .dwp for loose control"):
                verify_dwp_artifacts(dwp_bin, loose_bin)

    @patch("builtins.print")
    def test_main_rejects_same_recording_same_buildid_and_losses(self, mock_print):
        with tempfile.TemporaryDirectory() as tmp:
            dwp_data = Path(tmp) / "dwp.data"
            loose_data = Path(tmp) / "loose.data"
            dwp_data.write_bytes(b"")
            loose_data.write_bytes(b"")

            with patch("sys.argv", ["check_dwp.py", "--styles", "llvm", str(dwp_data), str(dwp_data)]):
                with self.assertRaises(SystemExit) as cm:
                    main()
                self.assertNotEqual(cm.exception.code, 0)

            key = ("123", "1.000000001", 0)
            dwp_sampled = {key: [("dwp_leaf", "/nonexistent/dwp-mixed", 0x1183)]}
            loose_sampled = {key: [("dwp_leaf", "/nonexistent/dwp-mixed-loose", 0x1183)]}
            dwp_parsed = parse_srcline_script(GOOD_DWP)
            loose_parsed = parse_srcline_script(GOOD_LOOSE)
            seen_dirs = []

            def fake_script(_perf, data, **kwargs):
                seen_dirs.append(kwargs["buildid_dir"])
                return (dwp_sampled if str(data) == str(dwp_data) else loose_sampled), 0

            def fake_style(_perf, data, _unwind, _style, **kwargs):
                seen_dirs.append(kwargs["buildid_dir"])
                kwargs["seen_losses"].add(("lost", "1"))
                return dwp_parsed if str(data) == str(dwp_data) else loose_parsed

            # Identical recorded build IDs fail.
            with (
                patch("sys.argv", ["check_dwp.py", "--styles", "llvm", str(dwp_data), str(loose_data)]),
                patch("check_dwp.perf_script", side_effect=fake_script),
                patch("check_dwp.recorded_build_id", side_effect=["aa" * 20, "aa" * 20]),
            ):
                with self.assertRaisesRegex(SystemExit, "distinct recorded build IDs"):
                    main()

            # Lost samples fail, and omitted --buildid-dir uses an isolated temp directory.
            seen_dirs.clear()
            mock_print.reset_mock()
            with (
                patch("sys.argv", ["check_dwp.py", "--styles", "llvm", str(dwp_data), str(loose_data)]),
                patch("check_dwp.perf_script", side_effect=fake_script),
                patch("check_dwp.run_style", side_effect=fake_style),
                patch("check_dwp.recorded_build_id", side_effect=["aa" * 20, "bb" * 20]),
            ):
                self.assertEqual(main(), 1)
            self.assertTrue(
                any(
                    "skipping offline .dwp/.dwo artifact verification" in " ".join(map(str, call.args))
                    and call.kwargs.get("file") is sys.stderr
                    for call in mock_print.call_args_list
                )
            )
            self.assertEqual(len(seen_dirs), 4)
            self.assertTrue(all(d is not None for d in seen_dirs))
            self.assertEqual(len(set(seen_dirs)), 1)

    def test_dwo_paths_handles_dwo_name_before_comp_dir_outside_build_root(self):
        info = """\
Contents of the .debug_info section (loaded from /other/bin/dwp-mixed-loose):
  Compilation Unit @ offset 0:
 <0><b>: Abbrev Number: 1 (DW_TAG_compile_unit)
    <20>   DW_AT_GNU_dwo_name: (indirect string, offset: 0): build/dwp-mixed/loose/gcc_unit.dwo
    <24>   DW_AT_comp_dir    : (indirect string, offset: 0x21): /repo-a
  Compilation Unit @ offset 0x38:
 <0><43>: Abbrev Number: 1 (DW_TAG_compile_unit)
    <48>   DW_AT_comp_dir    : (indirect string, offset: 0x21): /repo-b
    <4c>   DW_AT_GNU_dwo_name: (indirect string, offset: 0x52): build/dwp-mixed/loose/clang_unit.dwo
Contents of the .debug_info.dwo section (loaded from /repo-b/build/dwp-mixed/loose/clang_unit.dwo):
  Compilation Unit @ offset 0:
 <0><b>: Abbrev Number: 1 (DW_TAG_compile_unit)
    <10>   DW_AT_GNU_dwo_name: (indexed string: 0x40): build/dwp-mixed/loose/clang_unit.dwo
"""
        with patch("check_dwp.subprocess.check_output", return_value=info):
            self.assertEqual(
                dwo_paths("/other/bin/dwp-mixed-loose"),
                [
                    Path("/repo-a/build/dwp-mixed/loose/gcc_unit.dwo").resolve(),
                    Path("/repo-b/build/dwp-mixed/loose/clang_unit.dwo").resolve(),
                ],
            )
        missing_dir = """\
Contents of the .debug_info section (loaded from /other/bin/dwp-mixed-loose):
  Compilation Unit @ offset 0:
 <0><b>: Abbrev Number: 1 (DW_TAG_compile_unit)
    <20>   DW_AT_GNU_dwo_name: (indirect string, offset: 0): build/dwp-mixed/loose/gcc_unit.dwo
"""
        with patch("check_dwp.subprocess.check_output", return_value=missing_dir):
            with self.assertRaisesRegex(ValueError, "missing DW_AT_comp_dir"):
                dwo_paths("/other/bin/dwp-mixed-loose")

    @patch("builtins.print")
    def test_main_symfs_rejects_swapped_recordings_and_packaged_loose_control(self, _print):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            symfs_hier = root / "symfs-hier"
            symfs_flat = root / "symfs-flat"
            app_hier = symfs_hier / "app"
            app_hier.mkdir(parents=True)
            symfs_flat.mkdir(parents=True)
            dwp_pkg_dwo1 = root / "missing" / "pkg_gcc.dwo"
            dwp_pkg_dwo2 = root / "missing" / "pkg_clang.dwo"
            loose_dwo1 = root / "loose" / "gcc.dwo"
            loose_dwo2 = root / "loose" / "clang.dwo"
            loose_dwo1.parent.mkdir(parents=True)
            loose_dwo1.write_bytes(b"")
            loose_dwo2.write_bytes(b"")
            for base in (app_hier, symfs_flat):
                (base / "dwp-mixed").write_bytes(b"")
                (base / "dwp-mixed.dwp").write_bytes(b"")
                (base / "dwp-mixed-loose").write_bytes(b"")
            dwp_data = root / "dwp.data"
            loose_data = root / "loose.data"
            dwp_data.write_bytes(b"")
            loose_data.write_bytes(b"")

            key = ("123", "1.000000001", 0)
            dwp_sampled = {key: [("dwp_leaf", "/app/dwp-mixed", 0x1183)]}
            loose_sampled = {key: [("dwp_leaf", "/app/dwp-mixed-loose", 0x1183)]}
            dwp_parsed = parse_srcline_script(sample_output("/app/dwp-mixed"))
            loose_parsed = parse_srcline_script(sample_output("/app/dwp-mixed-loose"))

            def fake_script(_perf, data, **_kwargs):
                return (dwp_sampled if str(data) == str(dwp_data) else loose_sampled), 0

            def fake_style(_perf, data, _unwind, _style, **_kwargs):
                return dwp_parsed if str(data) == str(dwp_data) else loose_parsed

            def fake_bid(path):
                return "aa" * 20 if Path(path).name == "dwp-mixed" else "bb" * 20

            def fake_dwo_paths(path):
                if Path(path).name == "dwp-mixed":
                    return [dwp_pkg_dwo1, dwp_pkg_dwo2]
                return [loose_dwo1, loose_dwo2]

            valid_pkg = True

            def fake_readelf(cmd, env=None, text=True):
                target = Path(cmd[-1])
                if target.suffix == ".dwp":
                    return ".debug_cu_index .debug_line.dwo" if valid_pkg else ""
                if target.name == "gcc.dwo":
                    return ".debug_line.dwo"
                return ".debug_info.dwo"

            for symfs_arg in (str(symfs_hier), f"{symfs_hier},hierarchy", f"{symfs_flat},flat"):
                base_argv = ["check_dwp.py", "--styles", "llvm", "--symfs", symfs_arg]
                with (
                    self.subTest(symfs=symfs_arg),
                    patch("sys.argv", [*base_argv, str(dwp_data), str(loose_data)]),
                    patch("check_dwp.perf_script", side_effect=fake_script),
                    patch("check_dwp.run_style", side_effect=fake_style),
                    patch("check_dwp.recorded_build_id", side_effect=["aa" * 20, "bb" * 20]),
                    patch("check_dwp.read_build_id", side_effect=fake_bid),
                    patch("check_dwp.dwo_paths", side_effect=fake_dwo_paths),
                    patch("check_dwp.subprocess.check_output", side_effect=fake_readelf),
                ):
                    self.assertEqual(main(), 0)

                with (
                    self.subTest(swapped=symfs_arg),
                    patch("sys.argv", [*base_argv, str(loose_data), str(dwp_data)]),
                    patch("check_dwp.perf_script", side_effect=fake_script),
                    patch("check_dwp.recorded_build_id", side_effect=["bb" * 20, "aa" * 20]),
                    patch("check_dwp.read_build_id", side_effect=fake_bid),
                    patch("check_dwp.dwo_paths", side_effect=fake_dwo_paths),
                    patch("check_dwp.subprocess.check_output", side_effect=fake_readelf),
                ):
                    with self.assertRaisesRegex(SystemExit, "missing .dwp package"):
                        main()

            # Invalid --symfs layout fails immediately.
            with patch("sys.argv", ["check_dwp.py", "--symfs", f"{symfs_hier},bogus", str(dwp_data), str(loose_data)]):
                with self.assertRaises(SystemExit) as cm:
                    main()
                self.assertNotEqual(cm.exception.code, 0)

            # Empty/invalid .dwp package is rejected even when the file exists.
            valid_pkg = False
            with (
                patch("sys.argv", ["check_dwp.py", "--styles", "llvm", "--symfs", str(symfs_hier), str(dwp_data), str(loose_data)]),
                patch("check_dwp.perf_script", side_effect=fake_script),
                patch("check_dwp.recorded_build_id", side_effect=["aa" * 20, "bb" * 20]),
                patch("check_dwp.read_build_id", side_effect=fake_bid),
                patch("check_dwp.dwo_paths", side_effect=fake_dwo_paths),
                patch("check_dwp.subprocess.check_output", side_effect=fake_readelf),
            ):
                with self.assertRaisesRegex(SystemExit, "invalid .dwp package"):
                    main()
            valid_pkg = True

            # Loose .dwo still present for the packaged binary is rejected.
            dwp_pkg_dwo1.parent.mkdir(parents=True)
            dwp_pkg_dwo1.write_bytes(b"")
            with (
                patch("sys.argv", ["check_dwp.py", "--styles", "llvm", "--symfs", str(symfs_hier), str(dwp_data), str(loose_data)]),
                patch("check_dwp.perf_script", side_effect=fake_script),
                patch("check_dwp.recorded_build_id", side_effect=["aa" * 20, "bb" * 20]),
                patch("check_dwp.read_build_id", side_effect=fake_bid),
                patch("check_dwp.dwo_paths", side_effect=fake_dwo_paths),
                patch("check_dwp.subprocess.check_output", side_effect=fake_readelf),
            ):
                with self.assertRaisesRegex(SystemExit, "still has loose .dwo"):
                    main()
            dwp_pkg_dwo1.unlink()

            (app_hier / "dwp-mixed-loose.dwp").write_bytes(b"")
            with (
                patch("sys.argv", ["check_dwp.py", "--styles", "llvm", "--symfs", str(symfs_hier), str(dwp_data), str(loose_data)]),
                patch("check_dwp.perf_script", side_effect=fake_script),
                patch("check_dwp.recorded_build_id", side_effect=["aa" * 20, "bb" * 20]),
                patch("check_dwp.read_build_id", side_effect=fake_bid),
                patch("check_dwp.dwo_paths", side_effect=fake_dwo_paths),
                patch("check_dwp.subprocess.check_output", side_effect=fake_readelf),
            ):
                with self.assertRaisesRegex(SystemExit, "unexpected .dwp for loose control"):
                    main()

    def test_parse_symfs_and_recorded_build_id_never_uses_live_disk(self):
        self.assertEqual(parse_symfs("/tmp/root"), (Path("/tmp/root"), "hierarchy"))
        self.assertEqual(parse_symfs("/tmp/root,hierarchy"), (Path("/tmp/root"), "hierarchy"))
        self.assertEqual(parse_symfs("/tmp/root,flat"), (Path("/tmp/root"), "flat"))
        self.assertEqual(resolve_symfs_path("/tmp/root,flat", "/app/bin/dwp-mixed"), Path("/tmp/root/dwp-mixed"))
        self.assertEqual(
            resolve_symfs_path("/tmp/root,hierarchy", "/app/bin/dwp-mixed"),
            Path("/tmp/root/app/bin/dwp-mixed"),
        )
        with self.assertRaisesRegex(ValueError, "unsupported --symfs"):
            parse_symfs("/tmp/root,unknown")

        class FakePopen:
            def __init__(self, lines, returncode=0):
                self.stdout = lines
                self.returncode = returncode

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        dso = "/app/dwp-mixed"
        mmap_ok = [
            f"1 0x418 [0x98]: PERF_RECORD_MMAP2 1/1: [0x1000(0x1000) @ 0x1000 <bae435d9e7a672c1b3bf0667f6b1f4a0>]: r-xp {dso}\n".encode()
        ]
        with (
            patch("check_dwp.subprocess.Popen", return_value=FakePopen(mmap_ok)),
            patch("check_dwp.subprocess.check_output") as mock_out,
        ):
            self.assertEqual(recorded_build_id("perf", "a.data", dso), "bae435d9e7a672c1b3bf0667f6b1f4a0")
            mock_out.assert_not_called()

        mmap_none = [
            f"1 0x418 [0x98]: PERF_RECORD_MMAP2 1/1: [0x1000(0x1000) @ 0x1000 00:29 123 0]: r-xp {dso}\n".encode()
        ]
        missing_hdr = "# missing features: TRACING_DATA BUILD_ID BRANCH_STACK\n"
        with (
            patch("check_dwp.subprocess.Popen", return_value=FakePopen(mmap_none)),
            patch("check_dwp.subprocess.check_output", return_value=missing_hdr) as mock_out,
        ):
            with self.assertRaisesRegex(ValueError, "no recorded build ID"):
                recorded_build_id("perf", "a.data", dso)
            self.assertEqual(mock_out.call_count, 1)

        present_hdr = "# missing features: TRACING_DATA BRANCH_STACK\n"
        bid_line = f"{'cc' * 20} {dso}\n"
        with (
            patch("check_dwp.subprocess.Popen", return_value=FakePopen(mmap_none)),
            patch("check_dwp.subprocess.check_output", side_effect=[present_hdr, bid_line]) as mock_out,
        ):
            self.assertEqual(recorded_build_id("perf", "a.data", dso), "cc" * 20)
            self.assertEqual(mock_out.call_count, 2)

    @patch("builtins.print")
    def test_compares_leaf_srclines_by_symoff_and_offset(self, _print):
        k1 = ("123", "1.000000001", 0)
        k2 = ("123", "1.000000002", 0)
        line15_loose = parse_srcline_script(GOOD_LOOSE)[k1]
        line16_loose = parse_srcline_script(GOOD_LOOSE.replace("gcc_unit.c:15", "gcc_unit.c:16"))[k1]
        line15_dwp = parse_srcline_script(GOOD_DWP)[k1]
        line16_dwp = parse_srcline_script(GOOD_DWP.replace("gcc_unit.c:15", "gcc_unit.c:16"))[k1]
        line17_dwp = parse_srcline_script(GOOD_DWP.replace("gcc_unit.c:15", "gcc_unit.c:17"))[k1]
        bad_file_dwp = parse_srcline_script(GOOD_DWP.replace("gcc_unit.c:15", "wrong.c:15"))[k1]

        # Swapped srcline at a shared offset must fail even if valid elsewhere in loose.
        loose_s = {k1: [("dwp_leaf+0x23", "/tmp/dwp-mixed-loose", 0x555500001183)],
                   k2: [("dwp_leaf+0x36", "/tmp/dwp-mixed-loose", 0x555500001196)]}
        dwp_s = {k1: [("dwp_leaf+0x23", "/tmp/dwp-mixed", 0x666600001183)]}
        self.assertFalse(
            check_dwp_pair("llvm", loose_s, {k1: line15_loose, k2: line16_loose}, dwp_s, {k1: line16_dwp})
        )
        # Matching symoff across different ASLR base addresses passes.
        self.assertTrue(
            check_dwp_pair("llvm", loose_s, {k1: line15_loose, k2: line16_loose}, dwp_s, {k1: line15_dwp})
        )

        # Shared offset plus valid unshared offset passes.
        dwp_extra = {**dwp_s, k2: [("dwp_leaf+0x40", "/tmp/dwp-mixed", 0x6666000011a0)]}
        self.assertTrue(
            check_dwp_pair(
                "llvm", loose_s, {k1: line15_loose, k2: line16_loose},
                dwp_extra, {k1: line15_dwp, k2: line17_dwp},
            )
        )
        # Identical wrong/swapped lines in both loose and dwp recordings must fail.
        s_one_loose = {k1: [("dwp_leaf", "/tmp/dwp-mixed-loose", 0x555500001183)]}
        s_one_dwp = {k1: [("dwp_leaf", "/tmp/dwp-mixed", 0x555500001183)]}
        for label, mutate in (
            (
                "swapped_inlines",
                lambda t: t.replace(
                    "  clang_inline.h:15 (inlined)\n\t    5555000011c9 dwp_inline_outer\n  clang_inline.h:21 (inlined)",
                    "  clang_inline.h:21 (inlined)\n\t    5555000011c9 dwp_inline_outer\n  clang_inline.h:15 (inlined)",
                ),
            ),
            ("wrong_caller_line", lambda t: t.replace("clang_unit.c:23", "clang_unit.c:99")),
            ("leaf_before_body", lambda t: t.replace("gcc_unit.c:15", "gcc_unit.c:10")),
            ("leaf_after_body", lambda t: t.replace("gcc_unit.c:15", "gcc_unit.c:19")),
        ):
            with self.subTest(consistent_bad=label):
                bad_loose = parse_srcline_script(mutate(GOOD_LOOSE))
                bad_dwp = parse_srcline_script(mutate(GOOD_DWP))
                self.assertFalse(check_dwp_pair("llvm", s_one_loose, bad_loose, s_one_dwp, bad_dwp))

        # Invalid filename or out-of-body line at unshared offset fails.
        self.assertFalse(
            check_dwp_pair(
                "llvm", loose_s, {k1: line15_loose, k2: line16_loose},
                dwp_extra, {k1: line15_dwp, k2: bad_file_dwp},
            )
        )
        for bad_line in (1, 10, 19, 999):
            with self.subTest(bad_line=bad_line):
                bad_ln_dwp = parse_srcline_script(
                    GOOD_DWP.replace("gcc_unit.c:15", f"gcc_unit.c:{bad_line}")
                )[k1]
                self.assertFalse(
                    check_dwp_pair(
                        "llvm", loose_s, {k1: line15_loose, k2: line16_loose},
                        dwp_extra, {k1: line15_dwp, k2: bad_ln_dwp},
                    )
                )
        # Inconsistent srcline at an unshared offset fails.
        k3 = ("123", "1.000000003", 0)
        dwp_inc = {**dwp_extra, k3: [("dwp_leaf+0x40", "/tmp/dwp-mixed", 0x6666000011a0)]}
        self.assertFalse(
            check_dwp_pair(
                "llvm", loose_s, {k1: line15_loose, k2: line16_loose},
                dwp_inc, {k1: line15_dwp, k2: line16_dwp, k3: line17_dwp},
            )
        )
        # Disjoint offsets (zero overlap) fail.
        dwp_disjoint = {k1: [("dwp_leaf+0x40", "/tmp/dwp-mixed", 0x6666000011a0)]}
        self.assertFalse(
            check_dwp_pair("llvm", loose_s, {k1: line15_loose, k2: line16_loose}, dwp_disjoint, {k1: line17_dwp})
        )
        # Inconsistent loose srclines at the same offset fail.
        loose_conflict = {k1: [("dwp_leaf+0x23", "/tmp/dwp-mixed-loose", 0x555500001183)],
                          k2: [("dwp_leaf+0x23", "/tmp/dwp-mixed-loose", 0x555500001183)]}
        self.assertFalse(
            check_dwp_pair("llvm", loose_conflict, {k1: line15_loose, k2: line16_loose}, dwp_s, {k1: line15_dwp})
        )


if __name__ == "__main__":
    unittest.main()
