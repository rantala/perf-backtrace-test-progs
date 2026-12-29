# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_uprobe_offset import (
    NOP10,
    parse_load_segments,
    parse_probe_definition,
    parse_symbols,
    probe_definitions,
    uprobe_pie_info,
)

SAMPLE_BIASED = """\
ELF Header:
  Type:                              DYN (Position-Independent Executable file)
Program Headers:
  Type           Offset   VirtAddr           PhysAddr           FileSiz  MemSiz   Flg Align
  LOAD           0x000000 0x0000000000000000 0x0000000000000000 0x005400 0x005400 R   0x1000
  LOAD           0x005400 0x0000000000006400 0x0000000000006400 0x000800 0x000800 R E 0x1000
"""

SAMPLE_UNBIASED = """\
ELF Header:
  Type:                              DYN (Position-Independent Executable file)
Program Headers:
  Type           Offset   VirtAddr           PhysAddr           FileSiz  MemSiz   Flg Align
  LOAD           0x000000 0x0000000000000000 0x0000000000000000 0x005c00 0x005c00 R E 0x1000
"""


class UprobeOffsetTest(unittest.TestCase):
    def test_parse_load_segments_and_symbols(self):
        segs = parse_load_segments(SAMPLE_BIASED)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0], (0x0, 0x0, 0x5400, 0x5400, "R"))
        self.assertEqual(segs[1], (0x5400, 0x6400, 0x800, 0x800, "RE"))
        with self.assertRaises(ValueError):
            parse_load_segments("  Type: EXEC (Executable file)\n")
        syms = parse_symbols("0000000000006440 T uprobe_target\n0000000000006480 t uprobe_mid\n")
        self.assertEqual(syms, {"uprobe_target": 0x6440, "uprobe_mid": 0x6480})

    @patch("check_uprobe_offset.subprocess.check_output")
    def test_uprobe_pie_info_biased_and_unbiased(self, check_output):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "prog"
            buf = bytearray(0x7000)
            buf[0x5440 : 0x5440 + len(NOP10)] = NOP10
            exe.write_bytes(buf)
            check_output.side_effect = [
                SAMPLE_BIASED,
                "0000000000006440 T uprobe_target\n0000000000006480 T uprobe_mid\n",
            ]
            info = uprobe_pie_info(exe)
            for call in check_output.call_args_list:
                env = call.kwargs["env"]
                self.assertEqual(env["LC_ALL"], "C")
                self.assertEqual(env["PERF_CONFIG"], os.devnull)
                self.assertEqual(env["DEBUGINFOD_URLS"], "")
            self.assertEqual(info["bias"], 0x1000)
            self.assertEqual(info["target_off"], 0x5440)
            self.assertEqual(info["mid_off"], 0x5480)

            # Unbiased NOP10 at st_value fails the biased check.
            buf[0x6440 : 0x6440 + len(NOP10)] = NOP10
            exe.write_bytes(buf)
            check_output.side_effect = [
                SAMPLE_BIASED,
                "0000000000006440 T uprobe_target\n0000000000006480 T uprobe_mid\n",
            ]
            with self.assertRaisesRegex(ValueError, "unbiased st_value"):
                uprobe_pie_info(exe)

            # Missing non-executable large RO segment fails.
            check_output.side_effect = [
                SAMPLE_UNBIASED,
                "0000000000005440 T uprobe_target\n0000000000005480 T uprobe_mid\n",
            ]
            with self.assertRaisesRegex(ValueError, "non-executable PT_LOAD"):
                uprobe_pie_info(exe)

    def test_parse_probe_definition_and_bias_error(self):
        path = "/tmp/uprobe-workload-mold"
        self.assertEqual(
            parse_probe_definition(f"p:probe_uprobe/uprobe_target {path}:0x5440\n", "p", path, 0x5440),
            0x5440,
        )
        self.assertEqual(
            parse_probe_definition(f"r:probe_uprobe/uprobe_mid {path}:0x5480\n", "r", path, 0x5480),
            0x5480,
        )
        # Returning unbiased st_value instead of file offset must fail.
        with self.assertRaisesRegex(ValueError, "expected file offset 0x5440, got 0x6440"):
            parse_probe_definition(f"p:probe_uprobe/uprobe_target {path}:0x6440\n", "p", path, 0x5440)
        with self.assertRaisesRegex(ValueError, "expected probe kind"):
            parse_probe_definition(f"p:probe_uprobe/uprobe_mid {path}:0x5480\n", "r", path, 0x5480)

    @patch("check_uprobe_offset.subprocess.check_output")
    def test_probe_definitions_queries_both_symbols(self, check_output):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "prog"
            exe.write_bytes(b"")
            resolved = str(exe.resolve())
            check_output.side_effect = [
                f"p:probe_prog/uprobe_target {resolved}:0x5440\n",
                f"p:probe_prog/uprobe_mid {resolved}:0x5480\n",
                f"r:probe_prog/uprobe_mid {resolved}:0x5480\n",
            ]
            info = {"target_off": 0x5440, "mid_off": 0x5480}
            self.assertEqual(
                probe_definitions("perf", exe, info),
                {"uprobe_target": 0x5440, "uprobe_mid": 0x5480, "uprobe_mid%return": 0x5480},
            )
            for call in check_output.call_args_list:
                env = call.kwargs["env"]
                self.assertEqual(env["LC_ALL"], "C")
                self.assertEqual(env["PERF_CONFIG"], os.devnull)
                self.assertEqual(env["DEBUGINFOD_URLS"], "")
