# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from compare import (
    ANON_FRAME_POSITIONS,
    IFUNC_RESOLVER,
    SCENARIOS,
    UNPARSED,
    apply_symbol_maps,
    baseline_summary,
    check_baseline,
    check_scenario,
    check_unwind_stderr,
    classify,
    complete,
    fmt,
    landmark_function,
    load_symbol_map,
    parse,
    report_landmarks,
    scenario_sample_keys,
)


class CompareTest(unittest.TestCase):
    def test_alias_samples_are_selected_by_address(self):
        sampled = {
            1: [("spin", "app", 0x401000)],
            2: [("weak_spin", "app", 0x40100a)],
            3: [("[unknown]", "app", 0x401010)],
            4: [("spin", "app", 0x401011)],
        }
        self.assertEqual(scenario_sample_keys("alias_binding", sampled, "spin"), [1, 2, 3])
        self.assertEqual(scenario_sample_keys("frame_lld", sampled, "spin"), [1, 4])

    def test_alias_lazy_replay_is_checked_or_reported_as_skipped(self):
        stub = """#!/usr/bin/env python3
import sys
if "-h" in sys.argv:
    sys.exit(HELP)
leaf = "weak_spin" if "--lazy-load-symbols" in sys.argv else "spin"
print(f"123 1.0:    401001 {leaf} (/app)")
if "--hide-call-graph" not in sys.argv:
    print("    40101f middle (/app)")
    print("    401011 _start (/app)")
"""
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / "perf"
            cmd = [sys.executable, Path(__file__).with_name("compare.py"), "--perf", perf,
                   "--scenario", "alias_binding", "alias.data"]
            for help_text, status, message in (
                ("", 0, "skipping lazy replay"),
                ("--lazy-load-symbols", 1, "lazy symbol loading changed samples"),
            ):
                perf.write_text(stub.replace("HELP", repr(help_text)))
                perf.chmod(0o755)
                result = subprocess.run(cmd, capture_output=True, text=True)
                self.assertEqual(result.returncode, status, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)

    def test_newline_in_dso_preserves_the_frame_and_next_caller(self):
        for header in ("123 1.0:", "123 1.0:\n"):
            text = header + "    401000 plugin_run (/tmp/lib plugin\nname.so)\n    401010 main (prog)"
            self.assertEqual(parse(text, strict=True, keep_ip=True)[("123", "1.0", 0)], [
                ("plugin_run", "/tmp/lib plugin\nname.so", 0x401000),
                ("main", "prog", 0x401010),
            ])

    def test_incomplete_dso_stops_at_frame_or_sample_boundary(self):
        for tail in ("    401010 main (prog)", "123 2.0:    401010 main (prog)", "", "    401010 broken"):
            text = "123 1.0:\n    401000 plugin_run (/tmp/lib\n" + tail + "\nname.so)"
            self.assertEqual(parse(text)[("123", "1.0", 0)][0][0], UNPARSED)
            with self.assertRaises(ValueError):
                parse(text, strict=True)

    def test_go_preemption_landmarks_accept_both_assembly_symbol_spellings(self):
        for symbol in ("runtime.asyncPreempt", "runtime.sigtramp"):
            for suffix in ("", ".abi0"):
                with self.subTest(symbol=symbol + suffix):
                    self.assertEqual(
                        landmark_function((symbol + suffix, "go-preempt", 0)), symbol
                    )

    def test_landmark_accepts_any_listed_spelling_in_order(self):
        expected = ("ifunc_spin", IFUNC_RESOLVER, "ifunc_round", "main")
        chains = {
            "target": ("ifunc_spin", "ifunc_target", "ifunc_round", "main"),
            "inlined": ("ifunc_spin", "ifunc_resolver (inlined)", "_dl_fixup", "ifunc_round", "main"),
            "skipped": ("ifunc_spin", "ifunc_round", "main"),
            "reordered": ("ifunc_spin", "ifunc_round", "ifunc_target", "main"),
        }
        for label, chain in chains.items():
            frames = [(symbol, "prog", 0) for symbol in chain]
            sampled = {("1", 1.0, 0): frames}
            with self.subTest(label=label), redirect_stdout(io.StringIO()):
                self.assertEqual(
                    report_landmarks("prog", {"libdw": (sampled, 0.0)}, sampled, expected, required=True),
                    label in ("target", "inlined"),
                )

    def test_python_uses_the_native_leaf_to_count_jit_trampoline_recovery(self):
        stub = """#!/usr/bin/env python3
import sys

if "--hide-call-graph" in sys.argv:
    print("123 1.234567890:    401000 py_hot (/tmp/_pywork.so)")
    print("123 1.234567891:    401004 py_hot (/tmp/_pywork.so)")
    sys.exit(0)
print("123 1.234567890:")
print("    401000 py_hot (/tmp/_pywork.so)")
if "python.jit.data" in sys.argv:
    print("    401100 py::py_spin:/tmp/workload.py (/tmp/jitted-123-1.so)")
    print("    401200 py::py_callback:/tmp/workload.py (/tmp/jitted-123-2.so)")
    print("    401300 py_bridge (/tmp/_pywork.so)")
    print("    401400 py::py_outer:/tmp/workload.py (/tmp/jitted-123-3.so)")
"""
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / "perf"
            perf.write_text(stub)
            perf.chmod(0o755)
            out = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("compare.py")),
                    "--perf",
                    str(perf),
                    "--python",
                    "python.raw.data",
                    "python.jit.data",
                ],
                capture_output=True,
                text=True,
            )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Python raw: 2 sample(s) in py_hot", out.stdout)
        self.assertIn("libdw: py_spin 0/2, py_callback 0/2, py_bridge 0/2", out.stdout)
        self.assertIn("Python injected: 2 sample(s) in py_hot", out.stdout)
        self.assertIn("libdw: py_spin 1/2, py_callback 1/2, py_bridge 1/2, py_outer 1/2", out.stdout)

    def test_musl_start_is_a_root_only_in_the_c_library(self):
        samples = parse(
            "123 1.234:\n    401000 start (/usr/lib/x86_64-linux-musl/libc.so)\n\n"
            "123 1.235:\n    401000 start+0x1 (/lib/ld-musl-x86_64.so.1)\n\n"
            "123 1.236:\n    401000 start (/tmp/workload)\n"
        )
        self.assertEqual(list(map(complete, samples.values())), [True, True, False])

    def test_gccgo_reports_an_optimized_stack_growth_frame_and_segment_boundary(self):
        stub = """#!/usr/bin/env python3
import os
import sys
from pathlib import Path

if "--hide-call-graph" in sys.argv:
    print("123 1.234567890:    401000 main.spin (/tmp/go-gccgo)")
    sys.exit(0)
libunwind = "libunwind" in Path(os.environ["PERF_CONFIG"]).read_text()
print("123 1.234567890:")
print("    401000 main.spin (/tmp/go-gccgo)")
print("    401100 main.stackGrow.constprop.0 (/tmp/go-gccgo)")
if libunwind:
    print("    401200 __morestack (/tmp/go-gccgo)")
"""
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / "perf"
            perf.write_text(stub)
            perf.chmod(0o755)
            out = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("compare.py")),
                    "--perf",
                    str(perf),
                    "--scenario",
                    "go_stackgrow",
                    "go-gccgo.go_stackgrow.data",
                ],
                capture_output=True,
                text=True,
            )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("libunwind: main.stackGrow 1/1, __morestack 1/1", out.stdout)
        self.assertIn("libdw: main.stackGrow 1/1, __morestack 0/1", out.stdout)

    def test_c_signal_reports_recovery_beyond_signal_handler(self):
        stub = """#!/usr/bin/env python3
import os
import sys
from pathlib import Path

if "--hide-call-graph" in sys.argv:
    print("123 1.234567890:    401000 spin (/tmp/c-musl-O2)")
    print("123 1.234567891:    401004 spin (/tmp/c-musl-O2)")
    sys.exit(0)
libunwind = "libunwind" in Path(os.environ["PERF_CONFIG"]).read_text()
print("123 1.234567890:")
print("    401000 spin (/tmp/c-musl-O2)")
print("    401100 sig_handler (/tmp/c-musl-O2)")
print("    401200 __restore_rt (/lib/ld-musl-x86_64.so.1)")
if libunwind:
    print("    401300 raise (/lib/ld-musl-x86_64.so.1)")
    print("    401400 scenario_signal (/tmp/c-musl-O2)")
    print("    401500 main (/tmp/c-musl-O2)")
    print("    401600 _start (/tmp/c-musl-O2)")
"""
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / "perf"
            perf.write_text(stub)
            perf.chmod(0o755)
            out = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("compare.py")),
                    "--perf",
                    str(perf),
                    "--scenario",
                    "c_signal",
                    "c-musl-O2.c_signal.data",
                ],
                capture_output=True,
                text=True,
            )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(
            "libunwind: sig_handler 1/2, scenario_signal 1/2, main 1/2, stack root 1/2",
            out.stdout,
        )
        self.assertIn(
            "libdw: sig_handler 1/2, scenario_signal 0/2, main 0/2, stack root 0/2",
            out.stdout,
        )

    def test_ocaml_reports_ordered_frames_across_the_callback(self):
        stub = """#!/usr/bin/env python3
import os
import sys
from pathlib import Path

if "--hide-call-graph" in sys.argv:
    print("123 1.234567890:    401000 Workload.ocaml_spin_271 (/tmp/ocaml)")
    sys.exit(0)
libunwind = "libunwind" in Path(os.environ["PERF_CONFIG"]).read_text()
prefix = "Workload." if libunwind else "camlWorkload__"
print("123 1.234567890:")
print(f"    401000 {prefix}ocaml_spin_271 (/tmp/ocaml)")
print(f"    401100 {prefix}callback_body_305 (/tmp/ocaml)")
if libunwind:
    print("    401200 caml_callback_asm (/tmp/ocaml)")
    print("    401300 ocaml_call_back (/tmp/ocaml)")
    print("    401400 caml_c_call (/tmp/ocaml)")
    print(f"    401500 {prefix}scenario_callback_308 (/tmp/ocaml)")
else:
    # An outer frame alone does not count as recovery across the callback.
    print(f"    401500 {prefix}scenario_callback_308 (/tmp/ocaml)")
"""
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / "perf"
            perf.write_text(stub)
            perf.chmod(0o755)
            out = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).with_name("compare.py")),
                    "--perf",
                    str(perf),
                    "--scenario",
                    "ocaml_callback",
                    "ocaml.ocaml_callback.data",
                ],
                capture_output=True,
                text=True,
            )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("libunwind: callback_body 1/1, ocaml_call_back 1/1", out.stdout)
        self.assertIn(
            "libdw: callback_body 1/1, ocaml_call_back 0/1, scenario_callback 0/1",
            out.stdout,
        )

    def test_v8_reports_caller_recovery_for_the_same_jit_samples(self):
        stub = """#!/usr/bin/env python3
import os
import sys
from pathlib import Path

injected = "v8.jit.data" in sys.argv
libunwind = "--hide-call-graph" not in sys.argv and "libunwind" in Path(os.environ["PERF_CONFIG"]).read_text()
print("123 1.234567890:")
if injected:
    print("    401000 LazyCompile:*v8Spin /tmp/workload.js:3 (/tmp/jitted-123-1.so)")
    if libunwind:
        print("    401100 LazyCompile:*v8Inner /tmp/workload.js:10 (/tmp/jitted-123-2.so)")
        print("    401200 LazyCompile:*v8Outer /tmp/workload.js:14 (/tmp/jitted-123-3.so)")
else:
    print("    401000 [unknown] ([anon])")
"""
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / "perf"
            perf.write_text(stub)
            perf.chmod(0o755)
            cmd = [
                sys.executable,
                str(Path(__file__).with_name("compare.py")),
                "--perf",
                str(perf),
                "--v8",
                "v8.raw.data",
                "v8.jit.data",
            ]
            out = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertIn("V8: 1 sample(s) in v8Spin", out.stdout)
            self.assertIn("libunwind: raw depth 1.0, inner 1/1, outer 1/1", out.stdout)
            self.assertIn("libdw: raw depth 1.0, inner 0/1, outer 0/1", out.stdout)

            perf.write_text(stub.replace("*v8Spin ", "*other "))
            out = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(out.returncode, 1, out.stdout + out.stderr)
            self.assertIn("no samples in injected v8Spin", out.stdout)

    def test_preserves_samples_with_the_same_tid_and_time(self):
        samples = parse(
            "123 1.234:\n    401000 first (/tmp/workload)\n\n"
            "123 1.234:\n    401010 second (/tmp/workload)\n"
        )
        self.assertEqual(
            [chain[0][0] for chain in samples.values()], ["first", "second"]
        )

    def test_strict_checks_reject_skipped_callers_and_missing_overlap_samples(self):
        # Both backends produce the same reports and reach a stack root.
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / "perf"
            cmd = [sys.executable, str(Path(__file__).with_name("compare.py")), "--perf", str(perf)]
            for scenario, frames, diagnostic in (
                ("mixed_cfi", ("leaf", "bridge", "_start"), "0/1 chains matched"),
                ("fde_overlap", ("fde_prefix", "outer", "main", "_start"), "no samples in fde_tail"),
                ("fde_nested", ("fde_prefix", "outer", "main", "_start"), "no samples in fde_inner"),
            ):
                with self.subTest(scenario=scenario):
                    report = "123 1.234:\n" + "".join(f"    401000 {name} (/exe)\n" for name in frames)
                    perf.write_text("#!/usr/bin/env python3\nprint(" + repr(report) + ")\n")
                    perf.chmod(0o755)
                    result = subprocess.run(
                        [*cmd, "--scenario", scenario, "test.data"], capture_output=True, text=True
                    )
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    for style in ("libunwind", "libdw"):
                        self.assertIn(f"{style}: {diagnostic}", result.stdout)

    def test_scenario_checks_each_unwinder_and_reports_missing_samples(self):
        stub = """#!/usr/bin/env python3
import os
import sys
from pathlib import Path

assert "--ns" in sys.argv
if "--hide-call-graph" in sys.argv:
    print("123 1.234567890:    401000 spin (/tmp/cfi-edge)")
    if "crash.data" not in sys.argv:
        print("123 1.234567891:    401000 spin (/tmp/cfi-edge)")
    sys.exit(0)
libunwind = "libunwind" in Path(os.environ["PERF_CONFIG"]).read_text()
if "crash.data" in sys.argv and libunwind:
    sys.exit("unwinder failed")
print("123 1.234567890:")
if libunwind or "crash.data" in sys.argv or "both.data" in sys.argv:
    print("    401000 spin (/tmp/cfi-edge)")
    print("    401010 cfi_reg_ra (/tmp/cfi-edge)")
    print("    401020 main (/tmp/cfi-edge)")
"""
        with tempfile.TemporaryDirectory() as tmp:
            perf = Path(tmp) / "perf"
            perf.write_text(stub)
            perf.chmod(0o755)
            cmd = [
                sys.executable,
                str(Path(__file__).with_name("compare.py")),
                "--perf",
                str(perf),
                "--scenario",
                "reg_ra",
                "cfi-edge.data",
            ]
            out = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
            )
            self.assertEqual(out.returncode, 1, out.stderr)
            self.assertIn("libunwind: 1/2 chains matched", out.stdout)
            self.assertIn("libdw: 0/2 chains matched", out.stdout)
            self.assertIn("observed: <empty>", out.stdout)

            out = subprocess.run(
                [*cmd[:-1], "crash.data"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(out.returncode, 1, out.stderr)
            self.assertIn("perf script (libunwind) failed", out.stderr)
            self.assertIn("libdw: 1/1 chains matched", out.stdout)

            out = subprocess.run([*cmd[:-1], "both.data"], capture_output=True, text=True)
            self.assertEqual(out.returncode, 1, out.stderr)
            for style in ("libunwind", "libdw"):
                self.assertIn(f"{style}: 1/2 chains matched", out.stdout)

            perf.write_text(stub.replace("401000 spin", "401000 other"))
            out = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
            )
            self.assertEqual(out.returncode, 1, out.stderr)
            self.assertIn("libunwind: no samples in spin", out.stdout)
            self.assertIn("libdw: no samples in spin", out.stdout)

    def test_empty_override_without_samples_names_the_leaf(self):
        out = io.StringIO()
        with redirect_stdout(out):
            passed = check_scenario("x", "libunwind", {}, [], (), exact=True, leaf="spin")
        self.assertFalse(passed)
        self.assertIn("libunwind: no samples in spin", out.getvalue())

    def test_unnamed_frames_distinguish_instruction_pointers(self):
        first = parse("123 1.234:\n    401000 [unknown] (/tmp/sectionless)\n")
        second = parse("123 1.234:\n    401010 [unknown] (/tmp/sectionless)\n")
        sample = ("123", "1.234", 0)
        self.assertEqual(classify(first[sample], second[sample]), ("diverge", 0))
        self.assertIn("0x401000", fmt(first[sample][0]))

    def test_named_frames_compare_by_symbol(self):
        first = parse("123 1.234:\n    401000 spin (/tmp/workload)\n")
        second = parse("123 1.234:\n    401001 spin (/tmp/workload)\n")
        sample = ("123", "1.234", 0)
        self.assertEqual(classify(first[sample], second[sample]), ("same", None))

    def test_same_symbol_and_basename_in_distinct_mappings(self):
        def chain(directory):
            text = f"123 1.234:    401000 plugin_run (/tmp/{directory}/libplugin.so)"
            return next(iter(parse(text).values()))

        self.assertEqual(classify(chain("a"), chain("b")), ("diverge", 0))

    def test_deleted_dso_and_cpp_symbols_parse(self):
        text = (
            "123 1.234:\n"
            "    401000 foo(int, bar()) (/tmp/libwork.so (deleted))\n"
            "    401020 [unknown] (/memfd:jit (deleted))\n"
        )
        frames = parse(text)[("123", "1.234", 0)]
        self.assertEqual(
            frames,
            [
                ("foo(int, bar())", "/tmp/libwork.so (deleted)", None),
                ("[unknown]", "/memfd:jit (deleted)", 0x401020),
            ],
        )

    def test_dso_paths_with_parentheses_parse(self):
        text = (
            "123 1.234:\n"
            "    401000 spin (/tmp/dir (copy)/libfoo.so)\n"
            "    401020 outer (/tmp/dir (copy)/libfoo.so (deleted))\n"
            "    401040 foo (anonymous namespace)::bar() (/tmp/libwork.so)\n"
        )
        expected = [
            ("spin", "/tmp/dir (copy)/libfoo.so", None),
            ("outer", "/tmp/dir (copy)/libfoo.so (deleted)", None),
            ("foo (anonymous namespace)::bar()", "/tmp/libwork.so", None),
        ]
        self.assertEqual(parse(text)[("123", "1.234", 0)], expected)
        self.assertEqual(parse(text, strict=True)[("123", "1.234", 0)], expected)

    def test_unparsed_frames_stay_in_the_chain(self):
        text = (
            "123 1.234:\n"
            "    401000 spin (/bin/w)\n"
            "    401010 mid (/tmp/x)y/lib.so)\n"
            "    401020 _start (/bin/w)\n"
        )
        frames = parse(text)[("123", "1.234", 0)]
        self.assertEqual(
            frames,
            [
                ("spin", "/bin/w", None),
                (UNPARSED, "mid (/tmp/x)y/lib.so)", 0x401010),
                ("_start", "/bin/w", None),
            ],
        )
        self.assertEqual(parse(text, keep_ip=True)[("123", "1.234", 0)][1][2], 0x401010)
        with self.assertRaises(ValueError):
            parse(text, strict=True)

    def test_unparsed_kernel_frames_and_other_lines_are_dropped(self):
        text = (
            "123 1.234:\n"
            "    ffffffff96a00b90 foo (/lib/mod)x.ko)\n"
            "    not a frame\n"
            "    401000 spin (/bin/w)\n"
        )
        self.assertEqual(parse(text)[("123", "1.234", 0)], [("spin", "/bin/w", None)])

    def test_fmt_shows_dso_when_requested(self):
        frame = ("plugin_run", "/a/libplugin.so", None)
        self.assertEqual(fmt(frame), "plugin_run")
        self.assertEqual(fmt(frame, show_dso=True), "plugin_run [/a/libplugin.so]")

    def test_start_context_is_complete_root(self):
        frames = parse(
            "123 1.234:\n    401000 spin (/tmp/corner)\n    7f0000 __start_context (/lib/libc.so.6)\n"
        )[("123", "1.234", 0)]
        self.assertTrue(complete(frames))

    def test_inline_spin_body_fails_x86_sa_restorer_adj_landmark(self):
        expected = ("x86_adj_rt_spin", "x86_adj_rt_sig_handler", "x86_adj_rt_sigreturn_tramp",
                    "scenario_sa_restorer_adj", "main")
        raw = {("1", "1.0", 0): [("x86_adj_rt_spin", "edge-m32", 0x1000)]}
        expanded = {("1", "1.0", 0): [
            ("spin_body (inlined)", "edge-m32", 0x1000),
            *[(sym, "edge-m32", 0x1010) for sym in expected],
        ]}
        no_inline = {("1", "1.0", 0): [(sym, "edge-m32", 0x1010) for sym in expected]}
        with redirect_stdout(io.StringIO()):
            self.assertFalse(report_landmarks("edge-m32", {"libdw": (expanded, 0.0)}, raw, expected, required=True))
            self.assertTrue(report_landmarks("edge-m32", {"libdw": (no_inline, 0.0)}, raw, expected, required=True))

    def test_symbol_map_resolves_stripped_frames_and_verifies_build_id(self):
        bid = "aa" * 20
        with tempfile.TemporaryDirectory() as tmp:
            symmap_path = Path(tmp) / "sstrip.syms.json"
            symmap_path.write_text(json.dumps({
                "dso": "eh-split-phdr-sstrip",
                "build_id": bid,
                "symbols": {
                    "leaf": [0x401240, 0x401286],
                    "bridge": [0x4011E0, 0x401210],
                    "outer": [0x401210, 0x401240],
                    "main": [0x401080, 0x401120],
                },
            }), encoding="utf-8")
            sym_map = load_symbol_map(symmap_path)
            samples = {("1", "1.0", 0): [
                ("[unknown]", "/bin/eh-split-phdr-sstrip", 0x401250),
                ("[unknown]", "/bin/eh-split-phdr-sstrip", 0x4011F0),
                ("[unknown]", "/bin/eh-split-phdr-sstrip", 0x401220),
                ("[unknown]", "/bin/eh-split-phdr-sstrip", 0x4010A0),
            ]}
            apply_symbol_maps(samples, [sym_map])
            self.assertEqual(
                [frame[0] for frame in samples[("1", "1.0", 0)]],
                ["leaf", "bridge", "outer", "main"],
            )

            perf = Path(tmp) / "perf"
            perf.write_text(f"""#!/usr/bin/env python3
import os, sys
if sys.argv[1:3] == ['script', '-D']:
    print(f"1 0x418 [0x98]: PERF_RECORD_MMAP2 1/1: [0x400000(0x2000) @ 0 <{{os.environ['REC_BID']}}>]: r-xp /bin/eh-split-phdr-sstrip")
    sys.exit(0)
if '--hide-call-graph' in sys.argv:
    print("1 1.0:    401250 [unknown] (/bin/eh-split-phdr-sstrip)")
else:
    print("1 1.0:")
    print("    401250 [unknown] (/bin/eh-split-phdr-sstrip)")
    print("    4011f0 [unknown] (/bin/eh-split-phdr-sstrip)")
    print("    401220 [unknown] (/bin/eh-split-phdr-sstrip)")
    print("    4010a0 [unknown] (/bin/eh-split-phdr-sstrip)")
""")
            perf.chmod(0o755)
            cmd = [
                sys.executable, str(Path(__file__).with_name("compare.py")),
                "--perf", str(perf), "--symbol-map", str(symmap_path),
                "--scenario", "mixed_cfi", "eh-split-phdr-sstrip.data",
            ]
            ok = subprocess.run(cmd, env={**os.environ, "REC_BID": bid}, capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertIn("libunwind: 1/1 chains matched", ok.stdout)
            bad = subprocess.run(cmd, env={**os.environ, "REC_BID": "bb" * 20}, capture_output=True, text=True)
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            self.assertIn("!= symbol map", bad.stderr)

            # Reject short/odd build IDs and overlapping symbol ranges; allow 8-byte IDs and adjacent ranges.
            for label, payload, want_err in (
                ("short_2", {"dso": "x", "build_id": "ab", "symbols": {"a": [1, 2]}}, "invalid build_id"),
                ("short_14", {"dso": "x", "build_id": "a" * 14, "symbols": {"a": [1, 2]}}, "invalid build_id"),
                ("odd_len", {"dso": "x", "build_id": "a" * 17, "symbols": {"a": [1, 2]}}, "invalid build_id"),
                (
                    "overlap",
                    {"dso": "x", "build_id": "a" * 16, "symbols": {"a": [0x100, 0x120], "b": [0x11f, 0x130]}},
                    "overlapping symbol ranges",
                ),
            ):
                with self.subTest(bad_map=label):
                    bad_map = Path(tmp) / f"{label}.json"
                    bad_map.write_text(json.dumps(payload), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, want_err):
                        load_symbol_map(bad_map)
            adj_map = Path(tmp) / "adj.json"
            adj_map.write_text(json.dumps({
                "dso": "other-dso",
                "build_id": "c" * 16,
                "symbols": {"a": [0x100, 0x120], "b": [0x120, 0x140]},
            }), encoding="utf-8")
            self.assertEqual(load_symbol_map(adj_map)["build_id"], "c" * 16)

            # Duplicate --symbol-map for the same DSO is rejected.
            dup_cmd = [
                sys.executable, str(Path(__file__).with_name("compare.py")),
                "--perf", str(perf), "--symbol-map", str(symmap_path),
                "--symbol-map", str(symmap_path), "eh-split-phdr-sstrip.data",
            ]
            dup = subprocess.run(dup_cmd, env={**os.environ, "REC_BID": bid}, capture_output=True, text=True)
            self.assertEqual(dup.returncode, 2, dup.stdout + dup.stderr)
            self.assertIn("duplicate --symbol-map", dup.stderr)

            # Never-activated --symbol-map fails even in non-scenario report-only mode.
            unused_cmd = [
                sys.executable, str(Path(__file__).with_name("compare.py")),
                "--perf", str(perf), "--symbol-map", str(adj_map),
                "eh-split-phdr-sstrip.data",
            ]
            unused = subprocess.run(unused_cmd, env={**os.environ, "REC_BID": bid}, capture_output=True, text=True)
            self.assertEqual(unused.returncode, 1, unused.stdout + unused.stderr)
            self.assertIn("never matched any recording", unused.stderr)

            # Activating on only one of multiple recordings succeeds.
            multi_perf = Path(tmp) / "multi_perf"
            multi_perf.write_text(f"""#!/usr/bin/env python3
import os, sys
data = sys.argv[sys.argv.index('-i') + 1]
if sys.argv[1:3] == ['script', '-D']:
    print(f"1 0x418 [0x98]: PERF_RECORD_MMAP2 1/1: [0x400000(0x2000) @ 0 <{bid}>]: r-xp /bin/eh-split-phdr-sstrip")
    sys.exit(0)
print("1 1.0:")
if 'control' in data:
    print("    401250 leaf (/bin/eh-split-phdr-control)")
else:
    print("    401250 [unknown] (/bin/eh-split-phdr-sstrip)")
""")
            multi_perf.chmod(0o755)
            multi = subprocess.run(
                [
                    sys.executable, str(Path(__file__).with_name("compare.py")),
                    "--perf", str(multi_perf), "--symbol-map", str(symmap_path),
                    "eh-split-phdr-control.data", "eh-split-phdr-sstrip.data",
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(multi.returncode, 0, multi.stdout + multi.stderr)


class BaselineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.baseline = Path(tmp.name) / "baseline.json"
        self.perf = Path(tmp.name) / "perf"
        self.perf.write_text("""#!/usr/bin/env python3
import os, sys
from pathlib import Path
if '--hide-call-graph' in sys.argv:
    print('123 1.0: 401000 spin (/tmp/prog)')
    sys.exit(0)
lu = 'libunwind' in Path(os.environ['PERF_CONFIG']).read_text()
print('123 1.0:')
print('    401000 spin (/tmp/prog)')
print('    401010 cfi_reg_ra (/tmp/prog)')
print('    401020 main (/tmp/prog)')
print('    401030 _start (/tmp/prog)')
""")
        self.perf.chmod(0o755)

    def compare(self, *args, write=False, code=0):
        result = subprocess.run(
            [sys.executable, Path(__file__).with_name("compare.py"), "--perf", self.perf,
             "--write-baseline" if write else "--baseline", self.baseline, *args],
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stderr

    def test_baseline_and_regressions(self):
        self.compare("prog.data", write=True)
        self.compare("prog.data")
        data = json.loads(self.baseline.read_text())
        self.assertEqual(data["entries"]["prog"]["same_pct"], 100)
        self.perf.write_text(self.perf.read_text().replace(
            "print('    401030 _start (/tmp/prog)')",
            "print('    401030 [unknown] (/tmp/prog)' if lu else '    401030 _start (/tmp/prog)')",
        ))
        errors = self.compare("prog.data", code=1)
        for text in ("same_pct dropped", "complete_lu_pct dropped", "unknown_lu_pct rose",
                     "diverge_pct rose"):
            self.assertIn(text, errors)

    def test_zero_tolerance_detects_one_difference_in_20001(self):
        counts = {"libunwind": 20001, "libdw": 20001}
        row = dict(name="prog", n=20001, unpaired=0, depth=counts, done=counts,
                   unknown_samples={"libunwind": 0, "libdw": 0},
                   kinds={"same": 20001, "diverge": 0, "libunwind shorter": 0, "libdw shorter": 0})
        self.baseline.write_text(json.dumps(baseline_summary([row], None)))
        row["kinds"].update(same=20000, diverge=1)
        summary = baseline_summary([row], None)
        self.assertEqual(len(check_baseline(self.baseline, summary, 0)), 2)
        self.assertEqual(check_baseline(self.baseline, summary, 0.005), [])

    def test_tolerance_and_invalid_baseline(self):
        self.compare("prog.data", write=True)
        data = json.loads(self.baseline.read_text())
        entry = data["entries"]["prog"]
        entry["diverge_pct"] = 20  # Improvement is allowed.
        self.perf.write_text(self.perf.read_text().replace("_start", "[unknown]"))
        entry["complete_lu_pct"] = entry["complete_dw_pct"] = 5
        entry["unknown_lu_pct"] = entry["unknown_dw_pct"] = 95
        self.baseline.write_text(json.dumps(data))
        self.compare("prog.data")
        self.compare("prog.data", "--tolerance", "4.99", code=1)
        self.compare("prog.data", "--tolerance", "nan", code=2)
        del entry["same_pct"]
        self.baseline.write_text(json.dumps(data))
        self.assertIn("invalid", self.compare("prog.data", code=1))

    def test_malformed_baselines(self):
        self.compare("prog.data", write=True)
        summary = json.loads(self.baseline.read_text())
        for bad in ({"version": 2}, {"version": True}, {"entries": ["prog"]}, {"entries": {}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.baseline.write_text(json.dumps({**summary, **bad}))
                check_baseline(self.baseline, summary, 5)
        for value in (True, -1, 101, "100", None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "same_pct"):
                data = json.loads(json.dumps(summary))
                data["entries"]["prog"]["same_pct"] = value
                self.baseline.write_text(json.dumps(data))
                check_baseline(self.baseline, summary, 5)

    def test_optional_mean_depth_check(self):
        self.compare("prog.data", write=True)
        self.perf.write_text(self.perf.read_text().replace("print('    401020 main (/tmp/prog)')", ""))
        self.compare("prog.data")
        self.compare("prog.data", "--depth-tolerance", "1")
        errors = self.compare("prog.data", "--depth-tolerance", "0.99", code=1)
        self.assertIn("avg_depth_lu dropped", errors)
        self.assertIn("avg_depth_dw dropped", errors)
        self.compare("prog.data", "--depth-tolerance", "inf", code=2)

    def test_recording_set_and_scenario(self):
        self.compare("prog.data", "--scenario", "reg_ra", write=True)
        self.compare("prog.data", "--scenario", "reg_ra")
        self.assertIn("expected scenario", self.compare("prog.data", code=1))
        errors = self.compare("other.data", "--scenario", "reg_ra", code=1)
        self.assertIn("missing recording", errors)
        self.assertIn("missing from baseline", errors)
        saved = self.baseline.read_bytes()
        self.perf.write_text(self.perf.read_text().replace("cfi_reg_ra", "wrong"))
        self.compare("prog.data", "--scenario", "reg_ra", write=True, code=1)
        self.assertEqual(self.baseline.read_bytes(), saved)

    def test_unusable_recordings(self):
        self.assertIn("duplicate", self.compare("a/prog.data", "b/prog.data", write=True, code=1))
        self.perf.write_text("#!/bin/sh\n")
        self.assertIn("nonempty", self.compare("empty.data", write=True, code=1))
        self.perf.write_text("#!/bin/sh\necho '123 1.0:'\n")
        self.assertIn("no user frames", self.compare("empty.data", write=True, code=1))
        self.assertFalse(self.baseline.exists())

    def test_buildid_dir_passed_before_script(self):
        self.perf.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "assert sys.argv[1:4] == ['--buildid-dir', '/tmp/bid', 'script'], sys.argv\n"
            "print('123 1.0:')\n"
            "print('    401000 spin (/tmp/prog)')\n"
        )
        self.perf.chmod(0o755)
        self.compare("prog.data", "--buildid-dir", "/tmp/bid", write=True)

    def test_bounded_stop_scenario(self):
        self.perf.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "from pathlib import Path\n"
            "if '--hide-call-graph' in sys.argv:\n"
            "    print('123 1.0:    401000 spin (/tmp/prog)')\n"
            "    sys.exit(0)\n"
            "print('123 1.0:')\n"
            "if 'libdw' in Path(os.environ['PERF_CONFIG']).read_text():\n"
            "    print('    401000 spin (/tmp/prog)')\n"
            "    print('    401010 cfi_expr_stack_over (/tmp/prog)')\n"
        )
        self.perf.chmod(0o755)
        cmd = [
            sys.executable,
            str(Path(__file__).with_name("compare.py")),
            "--perf",
            str(self.perf),
            "--scenario",
            "stack_over",
            "prog.data",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        # Default mode requires at least the leaf frame (empty libunwind chain fails).
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("prog libunwind: 0/1 samples stopped cleanly (1 empty)", res.stdout)
        self.assertIn("prog libdw: 1/1 samples stopped cleanly", res.stdout)
        # With --expect-current, libunwind's known empty drop passes cleanly.
        res_cur = subprocess.run([*cmd[:-1], "--expect-current", cmd[-1]], capture_output=True, text=True)
        self.assertEqual(res_cur.returncode, 0, res_cur.stdout + res_cur.stderr)
        self.assertIn("prog libunwind: 1/1 samples stopped cleanly (1 empty)", res_cur.stdout)
        self.perf.write_text(
            self.perf.read_text()
            + "    print('    401020 bogus_caller (/tmp/prog)')\n"
        )
        res = subprocess.run([*cmd[:-1], "--expect-current", cmd[-1]], capture_output=True, text=True)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("prog libdw: 0/1 samples stopped cleanly", res.stdout)

        # Omitted sample key must NOT be treated as a clean empty stop.
        self.perf.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "if '--hide-call-graph' in sys.argv:\n"
            "    print('123 1.0:    401000 spin (/tmp/prog)')\n"
            "    sys.exit(0)\n"
            "# Emit nothing (sample omitted from unwinder output)\n"
        )
        res = subprocess.run([*cmd[:-1], "--expect-current", cmd[-1]], capture_output=True, text=True)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("missing 1 sample(s)", res.stdout)

    def replay_scenario(self, scenario, sampled, libunwind, libdw, *options):
        self.perf.write_text(f"""#!/usr/bin/env python3
import os, sys
from pathlib import Path
if '--hide-call-graph' in sys.argv:
    print({sampled!r})
elif 'libunwind' in Path(os.environ['PERF_CONFIG']).read_text():
    print({libunwind!r})
else:
    print({libdw!r})
""")
        return subprocess.run(
            [sys.executable, Path(__file__).with_name("compare.py"), "--perf", self.perf,
             "--scenario", scenario, *options, "prog.data"],
            capture_output=True, text=True,
        )

    def test_unparsed_sample_ip_cannot_hide_an_empty_chain(self):
        sampled = "123 1.0:    401000 spin (prog)\n123 2.0:    401000 spin"
        for scenario, callers in (
            ("reg_ra", ("cfi_reg_ra", "main")),
            ("newline_dso", ("dl_cb", "plugin_run", "scenario_newline_dso", "main")),
            ("stack_over", ()),
        ):
            with self.subTest(scenario=scenario):
                chain = "123 1.0:\n    401000 spin (prog)\n"
                chain += "".join(f"    401010 {fn} (prog)\n" for fn in callers)
                chain += "123 2.0:\n"
                result = self.replay_scenario(scenario, sampled, chain, chain)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("prog sample IPs: 1 <unparsed> frame(s)", result.stdout)

    def test_dso_name_scenarios_require_the_plugin_frame(self):
        sampled = "123 1.0:    401000 spin (prog)"
        chain = sampled + "\n    401010 dl_cb (prog)\n    401020 scenario_newline_dso (prog)\n    401030 main (prog)"
        for scenario in ("plain_dso", "newline_dso"):
            result = self.replay_scenario(scenario, sampled, chain, chain)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("plugin_run 0/1", result.stdout)

    def test_empty_override_requires_a_present_sample(self):
        sampled = "123 1.0:    401000 spin (prog)"
        dw = "123 1.0:\n    401000 spin (prog)\n    401010 cfi_expr_stack_mid (prog)\n    401020 main (prog)"
        for lu, code in (("123 1.0:", 0), ("", 1)):
            with self.subTest(libunwind=lu):
                result = self.replay_scenario("stack_mid", sampled, lu, dw, "--expect-current")
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                if code:
                    self.assertIn("missing 1 sample(s) from libunwind", result.stdout)

    def test_dso_reuse_only_pins_the_second_stop(self):
        sampled = "123 1.0:    401000 reuse_spin_a (a)\n123 2.0:    401000 reuse_spin_b (b)"
        a = "123 1.0:\n    401000 reuse_spin_a (a)\n    401010 reuse_entry_a (a)\n"
        b = "123 2.0:\n    401000 reuse_spin_b (b)\n    401010 reuse_entry_b (b)\n"
        callers = "    402000 run_phase (prog)\n    402010 main (prog)\n    402020 _start (prog)\n"
        full = a + callers + b + callers
        for dw, code in ((a + callers + b, 0), (a + b, 1), (full, 1)):
            with self.subTest(libdw=dw):
                result = self.replay_scenario("dso_reuse", sampled, full, dw, "--expect-current")
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertEqual(self.replay_scenario("dso_reuse", sampled, full, full).returncode, 0)

    def test_debuginfod_allows_only_the_leaf_libunwind_stop(self):
        sampled = "123 1.0:    401000 spin (prog)"
        leaf = "123 1.0:\n    401000 spin (prog)\n"
        callers = ("shlib_cb", "lib_inner", "lib_outer", "scenario_shlib", "main", "_start")
        full = leaf + "".join(f"    401010 {fn} (prog)\n" for fn in callers)
        malformed = full + "    401020 mystery\n"
        option = "--allow-libunwind-prefix"
        strict = self.replay_scenario("c_shlib", sampled, leaf, full)
        self.assertEqual(strict.returncode, 1)
        partial = leaf + "    401010 shlib_cb (prog)"
        for lu, dw, code in (
            (leaf, full, 0), (full, full, 0), (full, leaf, 1),
            (partial, full, 1),
            ("123 1.0:", full, 1), (leaf + "    401010 wrong (prog)", full, 1),
            (malformed, full, 1), (leaf, malformed, 1),
        ):
            with self.subTest(libunwind=lu, libdw=dw):
                result = self.replay_scenario("c_shlib", sampled, lu, dw, option)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        result = self.replay_scenario("reg_ra", sampled, leaf, full, option)
        self.assertEqual(result.returncode, 2)

    def test_loss_warnings_are_shown_once_per_file(self):
        self.perf.write_text(self.perf.read_text() + """
print('Processed 113 events and lost 1 chunks!', file=sys.stderr)
print('Processed 24 samples and lost 70.83%!', file=sys.stderr)
""")
        # A loss notice fails a scenario run, but is only shown once.
        stderr = self.compare(
            "--scenario", "reg_ra", "prog.data", "other.data", write=True, code=1
        )
        for data in ("prog.data", "other.data"):
            self.assertEqual(stderr.count(f"{data}: Processed 113 events and lost 1 chunks!"), 1)
            self.assertEqual(stderr.count(f"{data}: Processed 24 samples and lost 70.83%!"), 1)

    def test_proepi_requires_all_hits_but_only_reports_callers(self):
        lines = [
            f"123 {i}.0:    401000 {leaf} (prog)"
            for i, leaf in enumerate(("nocfi_pro_mid", "nocfi_epi_add", "nocfi_epi_pop") * 8)
        ]
        all_hits = "\n".join(lines)
        partial = "\n".join(lines[1:])
        full = self.replay_scenario("proepi", all_hits, all_hits, all_hits)
        self.assertEqual(full.returncode, 0, full.stdout + full.stderr)
        self.assertIn("8 sample(s) in nocfi_pro_mid", full.stdout)
        self.assertIn("call_with_zero_rbp 0/8", full.stdout)
        lost = self.replay_scenario("proepi", partial, partial, partial)
        self.assertEqual(lost.returncode, 1)
        self.assertIn("nocfi_pro_mid breakpoint hits: expected 8, got 7", lost.stdout)
        skipped = self.replay_scenario("proepi", all_hits, partial, all_hits)
        self.assertEqual(skipped.returncode, 1)
        self.assertIn("libunwind: 1 missing, 0 extra breakpoint samples", skipped.stdout)

    def test_unparsed_frame_fails_scenario_checks(self):
        # The line without a parenthesized DSO stays in the chain as
        # <unparsed>. The landmarks around it are all present, so only the
        # unparsed count can fail the scenario run.
        self.perf.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "if '--hide-call-graph' in sys.argv:\n"
            "    print('123 1.0:    401000 spin (/tmp/prog)')\n"
            "    print('123 2.0:    402000 spin (/tmp/prog)')\n"
            "    sys.exit(0)\n"
            "print('123 1.0:')\n"
            "print('    401000 spin (/tmp/prog)')\n"
            "print('    401080 mystery')\n"
            "print('    401100 sig_handler (/tmp/prog)')\n"
            "print('    401200 scenario_signal (/tmp/prog)')\n"
            "print('    401300 main (/tmp/prog)')\n"
            "print('123 2.0:')\n"
            "print('    402000 spin (/tmp/prog)')\n"
            "print('    402100 sig_handler (/tmp/prog)')\n"
            "print('    402200 scenario_signal (/tmp/prog)')\n"
            "print('    402300 main (/tmp/prog)')\n"
        )
        cmd = [
            sys.executable,
            str(Path(__file__).with_name("compare.py")),
            "--perf",
            str(self.perf),
            "prog.data",
        ]
        res = subprocess.run(
            [*cmd[:-1], "--scenario", "c_signal", cmd[-1]], capture_output=True, text=True
        )
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("prog libunwind: 1 <unparsed> frame(s)", res.stdout)
        self.assertIn("prog libdw: 1 <unparsed> frame(s)", res.stdout)
        # Without a scenario the count is only reported in the summary.
        res = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("unparsed lu/dw", res.stdout)
        self.assertRegex(res.stdout, r"(?m)^prog\s+2 .* 1/1\s")

    def test_bounded_stop_requires_the_faulting_frame(self):
        # div_zero's invalid rule belongs to its second frame, so a backend
        # that stops at the leaf has not reached it.
        self.perf.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "from pathlib import Path\n"
            "if '--hide-call-graph' in sys.argv:\n"
            "    print('123 1.0:    401000 spin (/tmp/prog)')\n"
            "    sys.exit(0)\n"
            "print('123 1.0:')\n"
            "print('    401000 spin (/tmp/prog)')\n"
            "if 'libdw' in Path(os.environ['PERF_CONFIG']).read_text():\n"
            "    print('    401010 cfi_expr_div_zero (/tmp/prog)')\n"
        )
        self.perf.chmod(0o755)
        cmd = [
            sys.executable,
            str(Path(__file__).with_name("compare.py")),
            "--perf",
            str(self.perf),
            "--scenario",
            "div_zero",
            "prog.data",
        ]
        for extra in ((), ("--expect-current",)):
            with self.subTest(extra=extra):
                res = subprocess.run([*cmd[:-1], *extra, cmd[-1]], capture_output=True, text=True)
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                self.assertIn("prog libunwind: 0/1 samples stopped cleanly", res.stdout)
                self.assertIn("prog libdw: 1/1 samples stopped cleanly", res.stdout)

    def test_expect_current_checks_known_divergence(self):
        self.perf.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "from pathlib import Path\n"
            "if '--hide-call-graph' in sys.argv:\n"
            "    print('123 1.0:    401000 spin (/tmp/prog)')\n"
            "    sys.exit(0)\n"
            "print('123 1.0:')\n"
            "print('    401000 spin (/tmp/prog)')\n"
            "print('    401010 cfi_expr_skip_end (/tmp/prog)')\n"
            "if 'libunwind' in Path(os.environ['PERF_CONFIG']).read_text():\n"
            "    print('    401020 main (/tmp/prog)')\n"
        )
        self.perf.chmod(0o755)
        base = [
            sys.executable,
            str(Path(__file__).with_name("compare.py")),
            "--perf",
            str(self.perf),
            "--scenario",
            "skip_end",
        ]
        self.assertEqual(subprocess.run([*base, "prog.data"], capture_output=True).returncode, 1)
        res = subprocess.run([*base, "--expect-current", "prog.data"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        # Drift past the documented stop must fail under exact --expect-current matching.
        self.perf.write_text(
            self.perf.read_text()
            + "else:\n    print('    401030 unexpected_extra (/tmp/prog)')\n"
        )
        res_drift = subprocess.run([*base, "--expect-current", "prog.data"], capture_output=True, text=True)
        self.assertEqual(res_drift.returncode, 1, res_drift.stdout + res_drift.stderr)

    def test_entry_start_divergence_applies_only_before_the_first_instruction(self):
        self.perf.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "from pathlib import Path\n"
            "print('123 1.0:')\n"
            "print('    401000 _start (/tmp/prog)')\n"
            "if '--hide-call-graph' in sys.argv:\n"
            "    sys.exit(0)\n"
            "if 'libdw' in Path(os.environ['PERF_CONFIG']).read_text():\n"
            "    print('    1 [unknown] ([unknown])')\n"
        )
        self.perf.chmod(0o755)
        base = [sys.executable, str(Path(__file__).with_name("compare.py")), "--perf", str(self.perf)]

        def run(scenario, *extra):
            return subprocess.run(
                [*base, "--scenario", scenario, *extra, "prog.data"], capture_output=True, text=True
            )

        res = run("entry_start")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("prog libunwind: 1/1 chains matched", res.stdout)
        self.assertIn("prog libdw: 0/1 chains matched", res.stdout)
        res = run("entry_start", "--expect-current")
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertEqual(run("entry_start_next", "--expect-current").returncode, 1)

    def test_jit_scenarios_validate_anon_dso_and_fp_callers(self):
        k = ("1", "1.0", 0)
        anon_chain = [
            ("spin", "/tmp/dynamic-corner", None),
            ("[unknown]", "/tmp/perf-1.map", 0x7F000000100B),
            ("scenario_jit_fp", "/tmp/dynamic-corner", None),
            ("main", "/tmp/dynamic-corner", None),
        ]
        bogus_chain = [
            ("spin", "/tmp/dynamic-corner", None),
            ("[unknown]", "[unknown]", 0xDEADBEEF),
            ("scenario_jit_fp", "/tmp/dynamic-corner", None),
            ("main", "/tmp/dynamic-corner", None),
        ]
        with redirect_stdout(io.StringIO()):
            self.assertTrue(
                check_scenario(
                    "dynamic-corner", "libunwind", {k: anon_chain}, [k],
                    SCENARIOS["jit_fp"],
                    anon_positions=ANON_FRAME_POSITIONS["jit_fp"],
                )
            )
            self.assertFalse(
                check_scenario(
                    "dynamic-corner", "libunwind", {k: bogus_chain}, [k],
                    SCENARIOS["jit_fp"],
                    anon_positions=ANON_FRAME_POSITIONS["jit_fp"],
                )
            )
            self.assertFalse(
                check_scenario(
                    "dynamic-corner", "libunwind", {k: anon_chain[:2]}, [k],
                    SCENARIOS["jit_fp"],
                    anon_positions=ANON_FRAME_POSITIONS["jit_fp"],
                )
            )
            self.assertTrue(
                check_scenario(
                    "dynamic-corner", "libunwind", {k: anon_chain[:2]}, [k],
                    SCENARIOS["jit_nofp"],
                    anon_positions=ANON_FRAME_POSITIONS["jit_nofp"],
                )
            )
            self.assertFalse(
                check_scenario(
                    "dynamic-corner", "libunwind", {k: bogus_chain[:2]}, [k],
                    SCENARIOS["jit_nofp"],
                    anon_positions=ANON_FRAME_POSITIONS["jit_nofp"],
                )
            )

    def test_check_unwind_stderr_rejects_missing_or_unknown_backend(self):
        check_unwind_stderr("", "perf script (libdw)")
        with self.assertRaisesRegex(RuntimeError, "not built into perf"):
            check_unwind_stderr(
                "Error: libunwind dwarf unwinding not built into perf\n",
                "perf script (libunwind)",
            )
        with self.assertRaisesRegex(RuntimeError, "Unknown unwind style"):
            check_unwind_stderr(
                "Unknown unwind style: bogus\n",
                "perf script (bogus)",
            )

    def test_c_pthreads_requires_multiple_tids_and_all_workers_unwound(self):
        script_head = (
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "from pathlib import Path\n"
            "hide = '--hide-call-graph' in sys.argv\n"
            "libdw = 'libdw' in Path(os.environ['PERF_CONFIG']).read_text()\n"
        )
        cases = (
            (
                "samples = [('10', True), ('20', True)]\n",
                0,
                "2 worker TID(s) sampled",
            ),
            (
                "samples = [('10', True), ('10', True)]\n",
                1,
                "expected samples from at least 2 worker TIDs",
            ),
            (
                "samples = [('10', True), ('20', not libdw)]\n",
                1,
                "2 worker TID(s) sampled",
            ),
        )
        base = [
            sys.executable,
            str(Path(__file__).with_name("compare.py")),
            "--perf",
            str(self.perf),
            "--scenario",
            "c_pthreads",
            "prog.data",
        ]
        for body, want_rc, want_text in cases:
            with self.subTest(body=body):
                self.perf.write_text(
                    script_head
                    + body
                    + "for i, (tid, full) in enumerate(samples):\n"
                    + "    stamp = f'1.{i:09d}'\n"
                    + "    if hide:\n"
                    + "        print(f'{tid} {stamp}:    401000 spin (/tmp/prog)')\n"
                    + "    else:\n"
                    + "        print(f'{tid} {stamp}:')\n"
                    + "        if full:\n"
                    + "            print('    401000 spin (/tmp/prog)')\n"
                    + "            print('    401010 thread_fn (/tmp/prog)')\n"
                )
                self.perf.chmod(0o755)
                res = subprocess.run(base, capture_output=True, text=True)
                self.assertEqual(res.returncode, want_rc, res.stdout + res.stderr)
                self.assertIn(want_text, res.stdout)

    def test_cache_stress_requires_generated_wrapper(self):
        cases = (
            (("stress_leaf", "stress_fn_0042", "stress_dispatch", "main"), 0, "stress_fn_* 1/1"),
            (("stress_leaf", "stress_dispatch", "main"), 1, "stress_fn_* 0/1"),
            (("stress_leaf", "stress_fn", "stress_dispatch", "main"), 1, "stress_fn_* 0/1"),
            (("stress_leaf", "stress_fn_*", "stress_dispatch", "main"), 1, "stress_fn_* 0/1"),
            (("stress_leaf", "stress_dispatch", "stress_fn_0042", "main"), 1, "stress_dispatch 0/1"),
        )
        sampled = "123 1.0:    401000 stress_leaf (/tmp/cache-stress)"
        for frames, want_rc, want_text in cases:
            with self.subTest(frames=frames):
                chain = "123 1.0:\n" + "".join(
                    f"    {0x401000 + 0x10 * i:x} {fn} (/tmp/cache-stress)\n"
                    for i, fn in enumerate(frames)
                )
                res = self.replay_scenario("cache_stress", sampled, chain, chain)
                self.assertEqual(res.returncode, want_rc, res.stdout + res.stderr)
                self.assertIn(want_text, res.stdout)

    def test_single_frame_landmark_and_tuple_bounded_stop_leaf(self):
        import compare

        key = ("123", "1.0", 0)
        sampled = {key: [("leaf", "/tmp/prog", 0x401000)]}
        full = {key: [("leaf", "/tmp/prog", 0x401000)]}
        empty = {key: []}
        with patch("builtins.print"):
            self.assertTrue(
                compare.report_landmarks(
                    "one", {"libunwind": (full, 0.0), "libdw": (full, 0.0)}, sampled, ("leaf",), required=True
                )
            )
            self.assertFalse(
                compare.report_landmarks(
                    "one", {"libunwind": (full, 0.0), "libdw": (empty, 0.0)}, sampled, ("leaf",), required=True
                )
            )
            alt_sampled = {key: [("leaf_b", "/tmp/prog", 0x401000)]}
            alt_ok = {key: [("leaf_b", "/tmp/prog", 0x401000), ("caller", "/tmp/prog", 0x401100)]}
            alt_bad = {key: [("leaf_b", "/tmp/prog", 0x401000), ("wrong", "/tmp/prog", 0x401200)]}
            with patch.dict(
                compare.BOUNDED_STOP_SCENARIOS,
                {"tuple_leaf_probe": (("leaf_a", "leaf_b"), "caller")},
            ):
                self.assertTrue(
                    compare.check_scenario_reports(
                        "t", "tuple_leaf_probe", alt_sampled,
                        {"libunwind": (alt_ok, 0.0), "libdw": (alt_ok, 0.0)},
                    )
                )
                self.assertFalse(
                    compare.check_scenario_reports(
                        "t", "tuple_leaf_probe", alt_sampled,
                        {"libunwind": (alt_ok, 0.0), "libdw": (alt_bad, 0.0)},
                    )
                )

    def test_optional_providers_never_excuse_missing_samples(self):
        import compare

        key = ("123", "1.0", 0)
        compact_chain = ("compact_leaf", "compact_v4_inner", "compact_v4_outer",
                         "compact_v4_caller", "compact_main_inner", "compact_main_outer", "main")
        cases = (
            ("reg_ra", ("spin", "cfi_reg_ra", "main"), ("spin",)),
            ("compact_debug", compact_chain, ("compact_leaf",)),
            ("entry_start", ("_start",), ("_start", "bogus")),
            ("stack_over", ("spin",), ()),
        )
        for scenario, ok_syms, c_bad_syms in cases:
            sampled = {key: [(ok_syms[0], "/tmp/prog", 0x401000)]}
            ok_rep = {key: [(sym, "/tmp/prog", 0x401000 + i * 0x10) for i, sym in enumerate(ok_syms)]}
            c_bad = {key: [(sym, "/tmp/prog", 0x401000 + i * 0x10) for i, sym in enumerate(c_bad_syms)]}
            with self.subTest(scenario=scenario), patch("builtins.print"):
                self.assertTrue(
                    compare.check_scenario_reports(
                        "t", scenario, sampled,
                        {"Rust": (ok_rep, 0.0), "C": (c_bad, 0.0), "libdw": (ok_rep, 0.0)},
                        optional_providers=("C",),
                        require_all_landmarks=True,
                    )
                )
                self.assertFalse(
                    compare.check_scenario_reports(
                        "t", scenario, sampled,
                        {"Rust": (ok_rep, 0.0), "C": ({}, 0.0), "libdw": (ok_rep, 0.0)},
                        optional_providers=("C",),
                        require_all_landmarks=True,
                    )
                )


if __name__ == "__main__":
    unittest.main()
