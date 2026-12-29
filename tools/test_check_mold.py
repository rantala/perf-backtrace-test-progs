# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from check_cases import check_uprobe_binary
from check_mold import (
    EXPECTED_LEAF_FRAMES,
    EXPECTED_MAIN_FRAMES,
    EXPECTED_V4_FRAMES,
    check_compact_mold,
    debug_info_summary,
    find_call_unwind_pc,
    has_advance_pc_from_zero,
    has_execute_only_load,
    parse_debuglink,
    parse_section_table,
    symbolize_address,
    symbolize_function_lines,
    validate_symbolized_frames,
)


class CheckMoldTest(unittest.TestCase):
    def test_parse_debuglink(self):
        crc = zlib.crc32(b"payload") & 0xFFFFFFFF
        raw = b"compact-mold-split.dbg\x00\x00" + struct.pack("<I", crc)
        self.assertEqual(parse_debuglink(raw), ("compact-mold-split.dbg", crc))
        for bad in (b"", b"\x00abc1234", b"nonul1234"):
            with self.assertRaises(ValueError):
                parse_debuglink(bad)

    def test_has_execute_only_load(self):
        xonly = """\
Program Headers:
  LOAD           0x000000 0x0000000000000000 0x0000000000000000 0x001000 0x001000 R   0x1000
  LOAD           0x001000 0x0000000000002000 0x0000000000002000 0x000800 0x000800   E 0x1000
"""
        normal = xonly.replace("  E ", "R E ")
        self.assertTrue(has_execute_only_load(xonly))
        self.assertFalse(has_execute_only_load(normal))

    def test_parse_section_table_and_debug_info_summary(self):
        ws = """\
  [ 1] .text             NOBITS          0000000000401000 001000 000200 00  AX  0   0 16
  [ 2] .debug_info       PROGBITS        0000000000000000 001000 000180 00      0   0  1
"""
        secs = parse_section_table(ws)
        self.assertEqual(secs[".text"], ("NOBITS", 0x200))
        self.assertEqual(secs[".debug_info"], ("PROGBITS", 0x180))

        info = """\
   Version:       4
    <10>   DW_AT_name        : compact_v4_caller
    <20>   DW_AT_name        : compact_dead_v4_0
   Version:       5
    <30>   DW_AT_name        : compact_leaf
    <40>   DW_AT_name        : main
"""
        versions, dead, live = debug_info_summary(info)
        self.assertEqual(versions, {4, 5})
        self.assertEqual(dead, {"compact_dead_v4_0"})
        self.assertEqual(live, {"compact_v4_caller", "compact_leaf", "main"})

    def test_has_advance_pc_from_zero(self):
        self.assertTrue(has_advance_pc_from_zero("  [0x00000075]  Advance PC by 2103680 to 0x201980\n"))
        self.assertTrue(has_advance_pc_from_zero("  Advance PC by 4198400 to 0x401000\n"))
        self.assertFalse(has_advance_pc_from_zero("  [0x00000099]  Advance PC by 4 to 0x401004\n"))
        self.assertFalse(has_advance_pc_from_zero("  [0x00000075]  Extended opcode 2: set Address to 0x401000\n"))

    def test_symbolize_address_and_validate_frames(self):
        good_out = (
            "compact_v4_inner\n/src/compact/inline_chain.h:11:9\n"
            "compact_v4_outer\n/src/compact/unit_v4.c:12:9\n"
            "compact_v4_caller\n/src/compact/unit_v4.c:17:9\n"
        )
        with patch("check_mold.subprocess.check_output", return_value=good_out) as mock_out:
            frames = symbolize_address("exe", 0x2019EC)
        self.assertIn("--no-debuginfod", mock_out.call_args.args[0])
        self.assertEqual(mock_out.call_args.kwargs["env"]["DEBUGINFOD_URLS"], "")
        self.assertEqual(
            frames,
            (
                ("compact_v4_inner", "inline_chain.h:11"),
                ("compact_v4_outer", "unit_v4.c:12"),
                ("compact_v4_caller", "unit_v4.c:17"),
            ),
        )
        self.assertTrue(validate_symbolized_frames(frames, EXPECTED_V4_FRAMES))
        for bad_out in (
            "",
            "only_one_line\n",
            "??\n??:0:0\n",
            "compact_v4_inner\n??:0:0\n",
            "compact_v4_inner\n/src/inline_chain.h:0:0\n",
        ):
            with (
                self.subTest(bad_out=bad_out),
                patch("check_mold.subprocess.check_output", return_value=bad_out),
                self.assertRaises(ValueError),
            ):
                symbolize_address("exe", 0x2019EC)

        for bad_frames in (
            (("??", "??:0"),),
            (("compact_v4_inner", "inline_chain.h:0"), *frames[1:]),
            (("compact_v4_inner", "inline_chain.h:12"), *frames[1:]),
            (frames[0], ("compact_v4_outer", "unit_v4.c:17"), ("compact_v4_caller", "unit_v4.c:12")),
            frames[1:],
            (("compact_v4_inner", "wrong.h:11"), *frames[1:]),
            (frames[1], frames[0], frames[2]),
        ):
            with self.subTest(bad_frames=bad_frames):
                self.assertFalse(validate_symbolized_frames(bad_frames, EXPECTED_V4_FRAMES))
        for bad_leaf in ((("compact_leaf", "main.c:23"),), (("compact_leaf", "main.c:33"),)):
            with self.subTest(bad_leaf=bad_leaf):
                self.assertFalse(validate_symbolized_frames(bad_leaf, EXPECTED_LEAF_FRAMES))

    def test_check_compact_mold_rejects_identical_bad_symbolization(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp)
            names = ("control", "compact", "split", "compact-split")
            for idx, name in enumerate(names):
                (bin_dir / f"compact-mold-{name}").write_bytes(b"")
                if name in ("split", "compact-split"):
                    payload = b"dbg"
                    (bin_dir / f"compact-mold-{name}.dbg").write_bytes(payload)
            crc = zlib.crc32(b"dbg") & 0xFFFFFFFF
            debuglink = b"compact-mold-split.dbg\x00\x00" + struct.pack("<I", crc)
            debuglink_cs = b"compact-mold-compact-split.dbg\x00\x00" + struct.pack("<I", crc)

            def fake_bid(path):
                return f"{names.index(Path(path).name.removeprefix('compact-mold-')):040x}"

            def fake_sec(path, _name):
                return 0, debuglink_cs if "compact-split" in str(path) else debuglink

            def fake_cmd(cmd, env=None, text=True):
                target = str(cmd[-1])
                if cmd[:2] == ["readelf", "-WS"]:
                    is_compact = "compact-mold-compact" in target
                    size = "100" if is_compact else "200"
                    t_type = "NOBITS" if target.endswith(".dbg") else "PROGBITS"
                    return (
                        f"  [ 1] .text {t_type} 0 0 100\n"
                        f"  [ 2] .debug_info PROGBITS 0 0 {size}\n"
                        f"  [ 3] .debug_line PROGBITS 0 0 {size}\n"
                    )
                if cmd[:2] == ["readelf", "--debug-dump=info"]:
                    dead = "" if "compact-mold-compact" in target else "DW_AT_name : compact_dead_v4_0\nDW_AT_name : compact_dead_v5_0\n"
                    return (
                        "Version: 4\nVersion: 5\n"
                        "DW_AT_name : compact_v4_caller\nDW_AT_name : compact_leaf\nDW_AT_name : main\n"
                        + dead
                    )
                if cmd[:2] == ["readelf", "-wl"]:
                    return "  Advance PC by 4096 to 0x1000\n"
                raise AssertionError(cmd)

            errors = []

            def check(cond, msg):
                if not cond:
                    errors.append(msg)

            bad_v4 = (("??", "??:0"),)
            bad_main = (("compact_main_inner", "main.c:36"),)
            bad_leaf = ((("compact_leaf", "wrong.c:28"),),)
            ok_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
            with (
                patch("check_mold.read_build_id", side_effect=fake_bid),
                patch("check_mold.section_bytes", side_effect=fake_sec),
                patch("check_mold.subprocess.check_output", side_effect=fake_cmd),
                patch("check_mold.function_ranges", return_value={"compact_leaf": (0x100, 0x140)}),
                patch("check_mold.find_call_unwind_pc", side_effect=[0x200, 0x300] * 4),
                patch("check_mold.symbolize_address", side_effect=[bad_v4, bad_main] * 4),
                patch("check_mold.symbolize_function_lines", return_value=bad_leaf),
                patch("check_mold.subprocess.run", return_value=ok_res),
            ):
                check_compact_mold(bin_dir, check, errors)
            self.assertEqual(len([e for e in errors if "unexpected v4 inline frames" in e]), 4)
            self.assertEqual(len([e for e in errors if "unexpected main inline frames" in e]), 4)
            self.assertEqual(len([e for e in errors if "unexpected compact_leaf symbolization" in e]), 4)
            self.assertEqual(len(EXPECTED_MAIN_FRAMES), 3)
            self.assertEqual(len(EXPECTED_LEAF_FRAMES), 1)

    def test_symbolize_function_lines_parses_blocks_and_rejects_errors(self):
        disasm = "  100:\t55\tpush %rbp\n  101:\t48 89 e5\tmov %rsp,%rbp\n"
        good_sym = (
            "compact_leaf\n/src/compact/main.c:25:1\n\n"
            "compact_leaf\n/src/compact/main.c:28:10\n"
        )
        with (
            patch("check_mold.function_ranges", return_value={"compact_leaf": (0x100, 0x104)}),
            patch("check_mold.subprocess.check_output", side_effect=[disasm, good_sym]) as mock_out,
        ):
            self.assertEqual(
                symbolize_function_lines("exe", "exe", "compact_leaf"),
                (
                    (("compact_leaf", "main.c:25"),),
                    (("compact_leaf", "main.c:28"),),
                ),
            )
            self.assertIn("--no-debuginfod", mock_out.call_args_list[1].args[0])
            self.assertEqual(mock_out.call_args_list[1].kwargs["env"]["DEBUGINFOD_URLS"], "")
        for bad_sym in (
            "compact_leaf\n/src/compact/main.c:25:1\n",
            "??\n??:0:0\n\ncompact_leaf\n/src/compact/main.c:28:10\n",
            "compact_leaf\n/src/compact/main.c:0:1\n\ncompact_leaf\n/src/compact/main.c:28:10\n",
        ):
            with (
                self.subTest(bad_sym=bad_sym),
                patch("check_mold.function_ranges", return_value={"compact_leaf": (0x100, 0x104)}),
                patch("check_mold.subprocess.check_output", side_effect=[disasm, bad_sym]),
                self.assertRaises(ValueError),
            ):
                symbolize_function_lines("exe", "exe", "compact_leaf")
        with (
            patch("check_mold.function_ranges", return_value={"compact_leaf": (0x100, 0x104)}),
            patch("check_mold.subprocess.check_output", return_value=""),
            self.assertRaisesRegex(ValueError, "no instructions"),
        ):
            symbolize_function_lines("exe", "exe", "compact_leaf")

    def test_check_compact_mold_rejects_divergent_compact_leaf_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp)
            names = ("control", "compact", "split", "compact-split")
            for name in names:
                (bin_dir / f"compact-mold-{name}").write_bytes(b"")
                if name in ("split", "compact-split"):
                    (bin_dir / f"compact-mold-{name}.dbg").write_bytes(b"dbg")
            crc = zlib.crc32(b"dbg") & 0xFFFFFFFF
            debuglink = b"compact-mold-split.dbg\x00\x00" + struct.pack("<I", crc)
            debuglink_cs = b"compact-mold-compact-split.dbg\x00\x00" + struct.pack("<I", crc)

            def fake_bid(path):
                return f"{names.index(Path(path).name.removeprefix('compact-mold-')):040x}"

            def fake_sec(path, _name):
                return 0, debuglink_cs if "compact-split" in str(path) else debuglink

            def fake_cmd(cmd, env=None, text=True):
                target = str(cmd[-1])
                if cmd[:2] == ["readelf", "-WS"]:
                    is_compact = "compact-mold-compact" in target
                    size = "100" if is_compact else "200"
                    t_type = "NOBITS" if target.endswith(".dbg") else "PROGBITS"
                    return (
                        f"  [ 1] .text {t_type} 0 0 100\n"
                        f"  [ 2] .debug_info PROGBITS 0 0 {size}\n"
                        f"  [ 3] .debug_line PROGBITS 0 0 {size}\n"
                    )
                if cmd[:2] == ["readelf", "--debug-dump=info"]:
                    dead = "" if "compact-mold-compact" in target else "DW_AT_name : compact_dead_v4_0\nDW_AT_name : compact_dead_v5_0\n"
                    return (
                        "Version: 4\nVersion: 5\n"
                        "DW_AT_name : compact_v4_caller\nDW_AT_name : compact_leaf\nDW_AT_name : main\n"
                        + dead
                    )
                if cmd[:2] == ["readelf", "-wl"]:
                    return "  Advance PC by 4096 to 0x1000\n"
                raise AssertionError(cmd)

            good_v4 = (
                ("compact_v4_inner", "inline_chain.h:11"),
                ("compact_v4_outer", "unit_v4.c:12"),
                ("compact_v4_caller", "unit_v4.c:17"),
            )
            good_main = (
                ("compact_main_inner", "main.c:36"),
                ("compact_main_outer", "main.c:41"),
                ("main", "main.c:73"),
            )
            good_leaf = ((("compact_leaf", "main.c:28"),),)
            shifted_leaf = ((("compact_leaf", "main.c:29"),),)
            errors = []

            def check(cond, msg):
                if not cond:
                    errors.append(msg)

            ok_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
            with (
                patch("check_mold.read_build_id", side_effect=fake_bid),
                patch("check_mold.section_bytes", side_effect=fake_sec),
                patch("check_mold.subprocess.check_output", side_effect=fake_cmd),
                patch("check_mold.function_ranges", return_value={"compact_leaf": (0x100, 0x140)}),
                patch("check_mold.find_call_unwind_pc", side_effect=[0x200, 0x300] * 4),
                patch("check_mold.symbolize_address", side_effect=[good_v4, good_main] * 4),
                patch(
                    "check_mold.symbolize_function_lines",
                    side_effect=[good_leaf, shifted_leaf, good_leaf, good_leaf],
                ),
                patch("check_mold.subprocess.run", return_value=ok_res),
            ):
                check_compact_mold(bin_dir, check, errors)
            self.assertEqual(len(errors), 1)
            self.assertIn("compact-mold-compact: llvm-symbolizer", errors[0])

    def test_check_compact_mold_rejects_consistent_wrong_lines_with_valid_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp)
            names = ("control", "compact", "split", "compact-split")
            for name in names:
                (bin_dir / f"compact-mold-{name}").write_bytes(b"")
                if name in ("split", "compact-split"):
                    (bin_dir / f"compact-mold-{name}.dbg").write_bytes(b"dbg")
            crc = zlib.crc32(b"dbg") & 0xFFFFFFFF
            debuglink = b"compact-mold-split.dbg\x00\x00" + struct.pack("<I", crc)
            debuglink_cs = b"compact-mold-compact-split.dbg\x00\x00" + struct.pack("<I", crc)

            def fake_bid(path):
                return f"{names.index(Path(path).name.removeprefix('compact-mold-')):040x}"

            def fake_sec(path, _name):
                return 0, debuglink_cs if "compact-split" in str(path) else debuglink

            def fake_cmd(cmd, env=None, text=True):
                target = str(cmd[-1])
                if cmd[:2] == ["readelf", "-WS"]:
                    is_compact = "compact-mold-compact" in target
                    size = "100" if is_compact else "200"
                    t_type = "NOBITS" if target.endswith(".dbg") else "PROGBITS"
                    return (
                        f"  [ 1] .text {t_type} 0 0 100\n"
                        f"  [ 2] .debug_info PROGBITS 0 0 {size}\n"
                        f"  [ 3] .debug_line PROGBITS 0 0 {size}\n"
                    )
                if cmd[:2] == ["readelf", "--debug-dump=info"]:
                    dead = "" if "compact-mold-compact" in target else "DW_AT_name : compact_dead_v4_0\nDW_AT_name : compact_dead_v5_0\n"
                    return (
                        "Version: 4\nVersion: 5\n"
                        "DW_AT_name : compact_v4_caller\nDW_AT_name : compact_leaf\nDW_AT_name : main\n"
                        + dead
                    )
                if cmd[:2] == ["readelf", "-wl"]:
                    return "  Advance PC by 4096 to 0x1000\n"
                raise AssertionError(cmd)

            bad_v4 = (
                ("compact_v4_inner", "inline_chain.h:11"),
                ("compact_v4_outer", "unit_v4.c:99"),
                ("compact_v4_caller", "unit_v4.c:17"),
            )
            bad_main = (
                ("compact_main_inner", "main.c:41"),
                ("compact_main_outer", "main.c:36"),
                ("main", "main.c:73"),
            )
            bad_leaf = ((("compact_leaf", "main.c:23"),),)
            errors = []

            def check(cond, msg):
                if not cond:
                    errors.append(msg)

            ok_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
            with (
                patch("check_mold.read_build_id", side_effect=fake_bid),
                patch("check_mold.section_bytes", side_effect=fake_sec),
                patch("check_mold.subprocess.check_output", side_effect=fake_cmd),
                patch("check_mold.function_ranges", return_value={"compact_leaf": (0x100, 0x140)}),
                patch("check_mold.find_call_unwind_pc", side_effect=[0x200, 0x300] * 4),
                patch("check_mold.symbolize_address", side_effect=[bad_v4, bad_main] * 4),
                patch("check_mold.symbolize_function_lines", return_value=bad_leaf),
                patch("check_mold.subprocess.run", return_value=ok_res),
            ):
                check_compact_mold(bin_dir, check, errors)
            self.assertEqual(len([e for e in errors if "unexpected v4 inline frames" in e]), 4)
            self.assertEqual(len([e for e in errors if "unexpected main inline frames" in e]), 4)
            self.assertEqual(len([e for e in errors if "unexpected compact_leaf symbolization" in e]), 4)

    def test_check_uprobe_binary_requires_entry_cfi_eh_hdr_calls_and_bias(self):
        nop10 = (
            "<uprobe_target>:\n"
            "  6ca0:\t66 2e 0f 1f 84 00 00 \tcs nopw 0x0(%rax,%rax,1)\n"
            "  6ca7:\t00 00 00 \n"
        )
        all_calls = {
            "uprobe_mid": "call 100 <spin>",
            "uprobe_outer": "call 100 <uprobe_mid>",
            "uprobe_loop": "call 100 <uprobe_target>",
            "main": "call 100 <uprobe_outer>\ncall 100 <uprobe_loop>",
        }
        good_cfi = {"CFA": "rsp+8", "ra": "c-8"}
        good_info = {"bias": 0x1000}
        ok_res = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")

        def run_case(*, cfi=good_cfi, eh_hdr=b"\x01", calls=all_calls, info=good_info):
            errors = []

            def check(cond, msg):
                if not cond:
                    errors.append(msg)

            with (
                patch("check_cases.function_ranges", return_value={"uprobe_target": (0x6CA0, 0x6CBD)}),
                patch("check_cases.subprocess.check_output", return_value=nop10),
                patch("check_cases.frame_columns", return_value=cfi),
                patch("check_cases.section_bytes", return_value=(0x2000, eh_hdr)),
                patch("check_cases.disassemble", side_effect=lambda _p, fn: calls[fn]),
                patch("check_cases.uprobe_pie_info", return_value=info),
                patch("check_cases.subprocess.run", return_value=ok_res),
            ):
                check_uprobe_binary("bin/uprobe-workload-mold", lambda b: b >= 0x1000, check, errors)
            return errors

        self.assertEqual(run_case(), [])
        self.assertTrue(any("entry row" in e for e in run_case(cfi={})))
        self.assertTrue(any(".eh_frame_hdr" in e for e in run_case(eh_hdr=b"")))
        self.assertTrue(any("must call uprobe_target" in e for e in run_case(calls={**all_calls, "uprobe_loop": "ret"})))
        self.assertTrue(any("bias" in e for e in run_case(info={"bias": 0})))

    def test_find_call_unwind_pc_named_stripped_and_multi_call(self):
        ranges = {
            "caller_fn": (0x401150, 0x401179),
            "first_helper": (0x401130, 0x401140),
            "target_fn": (0x401140, 0x401150),
        }
        named = (
            "  40115e:\te8 cd ff ff ff\tcall   401130 <first_helper>\n"
            "  401163:\t48 8b 7c 24 08\tmov    0x8(%rsp),%rdi\n"
            "  40116b:\te8 d0 ff ff ff\tcall   401140 <target_fn>\n"
            "  401170:\t48 83 c4 10\tadd    $0x10,%rsp\n"
        )
        stripped_0x = (
            "  40115e:\te8 cd ff ff ff\tcall   0x401130\n"
            "  401163:\t48 8b 7c 24 08\tmov    0x8(%rsp),%rdi\n"
            "  40116b:\te8 d0 ff ff ff\tcall   0x401140\n"
            "  401170:\t48 83 c4 10\tadd    $0x10,%rsp\n"
        )
        stripped_plain = (
            "  40115e:\te8 cd ff ff ff\tcall   401130\n"
            "  401163:\t48 8b 7c 24 08\tmov    0x8(%rsp),%rdi\n"
            "  40116b:\te8 d0 ff ff ff\tcall   401140\n"
            "  401170:\t48 83 c4 10\tadd    $0x10,%rsp\n"
        )
        stripped_plt = (
            "  40115e:\te8 cd ff ff ff\tcall   401130 <__fprintf_chk@plt+0x10>\n"
            "  401163:\t48 8b 7c 24 08\tmov    0x8(%rsp),%rdi\n"
            "  40116b:\te8 d0 ff ff ff\tcall   401140 <__fprintf_chk@plt+0x20>\n"
            "  401170:\t48 83 c4 10\tadd    $0x10,%rsp\n"
        )
        with patch("check_mold.function_ranges", return_value=ranges):
            for label, disasm in (
                ("named", named),
                ("stripped_0x", stripped_0x),
                ("stripped_plain", stripped_plain),
                ("stripped_plt", stripped_plt),
            ):
                with (
                    self.subTest(label=label),
                    patch("check_mold.subprocess.check_output", return_value=disasm) as mock_out,
                ):
                    got = find_call_unwind_pc("exe", "dbg", "caller_fn", "target_fn")
                    self.assertEqual(got, 0x40116F)
                    env = mock_out.call_args.kwargs["env"]
                    self.assertEqual(env["LC_ALL"], "C")
                    self.assertEqual(env["DEBUGINFOD_URLS"], "")
            with (
                patch("check_mold.subprocess.check_output", return_value=stripped_plain.splitlines()[0] + "\n"),
                self.assertRaisesRegex(ValueError, "could not find call"),
            ):
                find_call_unwind_pc("exe", "dbg", "caller_fn", "target_fn")
