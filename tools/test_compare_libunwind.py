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
sub_idx = 1
if len(args) > 2 and args[1] == "--buildid-dir":
    sub_idx = 3
sub = args[sub_idx]
if sub == "version":
    print("libunwind: [ on  ]")
    print("libdw-dwarf-unwind: [ on  ]")
    sys.exit(0)
data = args[args.index("-i") + 1]
if sub == "evlist":
    print("IP|CALLCHAIN" if data == "fp" else "IP|REGS_USER|STACK_USER")
    sys.exit(0)
if sub == "report":
    rust = Path(os.environ["LD_LIBRARY_PATH"].split(":")[0]).name == "rust"
    print("# (Tip: random tip)" if rust else "# (Tip: other tip)")
    print(" 100.00%  spin")
    if data == "report_diff" and rust:
        print("            |--caller_rust")
    else:
        print("            |--caller")
    sys.exit(0)
assert sub == "script" and "--ns" in args
assert ("--no-inline" in args) == (data != "inline")
assert args[args.index("--symfs") + 1] == "/guest"
rust = Path(os.environ["LD_LIBRARY_PATH"].split(":")[0]).name == "rust"
raw = "--hide-call-graph" in args
libdw = "--unwind-style=libdw" in args
assert raw or libdw or "--unwind-style=libunwind" in args
if data == "check_buildid":
    assert "--buildid-dir" in args and args[args.index("--buildid-dir") + 1]
if data == "broken" and rust:
    sys.exit("unwind failed")
if data == "none":
    sys.exit(0)
if (data == "missing_ref" and not rust) or (data == "missing_dw" and libdw):
    sys.exit(0)
count = 3 if data == "extra_dw" and libdw else 2
if data in ("entry", "entry_bogus"):
    count = 1
if data == "loss":
    print("Processed 3 samples and lost 33.33%!", file=sys.stderr)
for i in range(count):
    if i and data == "missing" and not raw:
        continue
    print("123 1.234567890:")
    if data == "empty_ref" and not rust:
        continue
    if i and rust and data == "empty":
        continue
    if data == "inline":
        print("    401000 inline_leaf(unsigned long) (/exe)")
        if raw:
            continue
        for level in ("lv4", "lv3", "lv2", "lv1", "outer"):
            print(f"    401010 inline_{level}(unsigned long) (inlined)")
        print("    401020 main (/exe)")
        continue
    if data.startswith("entry"):
        print("    401000 _start (/exe)")
        if libdw and data == "entry_bogus":
            print("    1 [unknown] ([unknown])")
        continue
    print("    401000 spin (/exe)")
    if raw or data == "leaf":
        continue
    if data.startswith("outermost"):
        print("    401011 context_fn (/exe)")
        print("    401021 start_context (/exe)")
        if data == "outermost_extra":
            print("    401031 main (/exe)")
        continue
    if i and rust and data == "bad":
        print("    malformed")
    if data == "rust_fix":
        if rust or libdw:
            print("    401011 cfi_reg_ra (/exe)")
            print("    401020 main (/exe)")
        else:
            print("    401011 cfi_reg_ra (/exe)")
        continue
    ip = "401012" if i and rust and not libdw and data == "ip" else "401011"
    print(f"    {ip} caller (/exe)")
""",
        )

    def script(self, name, text):
        path = self.root / name
        path.write_text(text)
        path.chmod(0o755)

    def replay(self, *files, extra=(), use_ref_lib=True):
        cmd = [
            sys.executable,
            Path(__file__).with_name("compare_libunwind.py"),
            "--rust-lib",
            self.root / "rust",
        ]
        if use_ref_lib:
            cmd.extend(["--ref-lib", self.root / "ref"])
        cmd.extend(["--symfs", "/guest", *extra, *files])
        return subprocess.run(
            cmd,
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
        self.assertIn("Rust:  <empty>", result.stdout)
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

    def test_three_way_libdw_triage_and_allow_rust_wins(self):
        strict = self.replay("rust_fix", extra=("--with-libdw", "--scenario", "reg_ra"))
        self.assertEqual(strict.returncode, 1)
        self.assertIn("[Rust==libdw]", strict.stdout)
        self.assertIn("3-way Rust==libdw 2, C==libdw 0, all-differ 0", strict.stdout)
        self.assertIn("rust_fix Rust: 2/2 chains matched", strict.stdout)
        self.assertIn("rust_fix C: 0/2 chains matched", strict.stdout)

        allowed = self.replay(
            "rust_fix",
            extra=(
                "--with-libdw",
                "--allow-rust-libdw-matches",
                "--scenario",
                "reg_ra",
            ),
        )
        self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)

    def test_single_frame_scenario_needs_no_callers(self):
        args = ("--with-libdw", "--scenario", "entry_start")
        ok = self.replay("entry", extra=args)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("entry libdw: 1/1 chains matched", ok.stdout)

        bogus = self.replay("entry_bogus", extra=args)
        self.assertEqual(bogus.returncode, 1)
        self.assertIn("entry_bogus libdw: 0/1 chains matched", bogus.stdout)

        extra = self.replay("entry_extra", extra=args)
        self.assertEqual(extra.returncode, 1)
        self.assertIn("_start breakpoint hits: expected 1, got 2", extra.stdout)

        unchecked = self.replay("entry")
        self.assertEqual(unchecked.returncode, 1)
        self.assertIn("recovered no callers", unchecked.stderr)

    def test_loss_warning_for_each_recording_only_once(self):
        result = self.replay("loss", extra=("--with-libdw", "--bench"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr.count("loss: Processed 3 samples and lost 33.33%!"), 1)

    def test_inline_scenario_replays_with_inline_expansion(self):
        result = self.replay("inline", extra=("--with-libdw", "--scenario", "cpp_inlines"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("2 samples, 0 mismatches", result.stdout)

    def test_outermost_rejects_a_further_caller(self):
        ok = self.replay("outermost", extra=("--scenario", "outermost"))
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        extra = self.replay("outermost_extra", extra=("--scenario", "outermost"))
        self.assertEqual(extra.returncode, 1)
        self.assertIn("outermost_extra Rust: 0/2 chains matched", extra.stdout)

    def test_three_way_detects_rust_regression(self):
        result = self.replay(
            "ip", extra=("--with-libdw", "--allow-rust-libdw-matches")
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("[C==libdw]", result.stdout)
        self.assertIn("C==libdw 1", result.stdout)

    def test_allowed_differences_still_require_all_sample_keys(self):
        extra = ("--with-libdw", "--allow-rust-libdw-matches")
        for data in ("missing_ref", "missing_dw", "extra_dw"):
            with self.subTest(data=data):
                result = self.replay(data, extra=extra)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("[unpaired]", result.stdout)
                self.assertIn("<missing sample>", result.stdout)
        result = self.replay("empty_ref", extra=extra)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("C:     <empty>", result.stdout)

    def test_report_comparison_and_bench_and_buildid_dir(self):
        ok = self.replay(
            "check_buildid", extra=("--report", "--bench", "--no-buildid-cache")
        )
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("perf report matches", ok.stdout)
        self.assertIn("bench: Rust", ok.stdout)

        diff = self.replay("report_diff", extra=("--report",))
        self.assertEqual(diff.returncode, 1)
        self.assertIn("perf report differs", diff.stdout)
        self.assertIn("+            |--caller_rust", diff.stdout)

    def test_arch_selection_and_reference_perf(self):
        (self.root / "rust" / "libunwind-arm.so.11").touch()
        (self.root / "ref" / "libunwind-arm.so.11").touch()
        self.script(
            "ldd",
            """#!/bin/sh
first="${LD_LIBRARY_PATH%%:*}"
echo "libunwind-x86_64.so.11 => $(dirname "$0")/rust/libunwind-x86_64.so.11 (0x1234)"
echo "libunwind-arm.so.11 => $first/libunwind-arm.so.11 (0x5678)"
""",
        )
        res = self.replay("ok", extra=("--arch", "arm"))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("libunwind-arm.so.11:", res.stdout)

        ref_perf = self.root / "ref-perf"
        ref_perf.write_text(
            "#!/bin/sh\n"
            f'exec env LD_LIBRARY_PATH="{self.root}/ref" "{self.root}/perf" "$@"\n'
        )
        ref_perf.chmod(0o755)
        res2 = self.replay(
            "ok",
            extra=("--arch", "arm", "--reference-perf", str(ref_perf)),
            use_ref_lib=False,
        )
        self.assertEqual(res2.returncode, 0, res2.stdout + res2.stderr)
        self.assertIn("reference perf", res2.stdout)


if __name__ == "__main__":
    unittest.main()
