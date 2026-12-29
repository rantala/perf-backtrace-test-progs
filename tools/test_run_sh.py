# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

STUB_PERF = """#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

argv = sys.argv[1:]
if argv and argv[0] == "record":
    with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps(argv) + "\\n")
    out = argv[argv.index("-o") + 1]
    Path(out).touch()
    if "STUB_WARNING" in os.environ:
        print(os.environ["STUB_WARNING"], file=sys.stderr)
    sys.exit(0)

data = argv[argv.index("-i") + 1] if "-i" in argv else ""
if "stack_dump_short" in data:
    samples = [(1, ("stack_dump_leaf",))]
elif "dynamic-corner.jit_fp" in data:
    samples = [(1, ("spin", "[unknown]", "scenario_jit_fp", "main"))]
elif "dynamic-corner.jit_nofp" in data:
    samples = [(1, ("spin", "[unknown]"))]
elif "dynamic-corner." in data:
    samples = [(1, ("spin", "dl_cb", "plugin_run", "scenario_newline_dso", "main"))]
elif "proepi" in data:
    samples = [
        (i, (leaf, "call_with_zero_rbp", "scenario_proepi", "main"))
        for i, leaf in enumerate(("nocfi_pro_mid", "nocfi_epi_add", "nocfi_epi_pop") * 8)
    ]
else:
    samples = [(1, ("spin", "main"))]
for tick, chain in samples:
    stamp = f"1.{tick:09d}"
    if "--hide-call-graph" in argv:
        print(f"123 {stamp}:    401000 {chain[0]} (/tmp/prog)")
    else:
        print(f"123 {stamp}:")
        for i, symbol in enumerate(chain):
            dso = "/tmp/perf-123.map" if symbol == "[unknown]" else "/tmp/prog"
            print(f"    {0x401000 + 0x100 * i:x} {symbol} ({dso})")
"""

STUB_NM = """#!/bin/sh
for sym in nocfi_pro_mid nocfi_epi_add nocfi_epi_pop; do
\techo "0000000000401000 T $sym"
done
"""


@unittest.skipUnless(shutil.which("cc") and shutil.which("readelf"), "needs cc and readelf")
class RunShTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "tools").mkdir()
        (self.root / "bin").mkdir()
        for name in ("run.sh", "compare.py"):
            (self.root / "tools" / name).symlink_to(ROOT / "tools" / name)
        src = self.root / "prog.c"
        src.write_text("int main(void) { return 0; }\n")
        prog = self.root / "bin" / "prog"
        subprocess.run(["cc", "-O2", "-o", str(prog), str(src)], check=True)
        for name in ("cfi-edge", "fallback-edge", "dynamic-corner"):
            shutil.copy(prog, self.root / "bin" / name)
        foreign = bytearray(prog.read_bytes())
        # Pick an e_machine different from the native compiler's output.
        machine = int.from_bytes(foreign[18:20], sys.byteorder)
        other = 62 if machine == 183 else 183  # EM_X86_64 or EM_AARCH64
        foreign[18:20] = other.to_bytes(2, sys.byteorder)
        (self.root / "bin" / "foreign-prog").write_bytes(bytes(foreign))
        stubbin = self.root / "stubbin"
        stubbin.mkdir()
        self.perf = stubbin / "perf"
        self.perf.write_text(STUB_PERF)
        nm = stubbin / "nm"
        nm.write_text(STUB_NM)
        for path in (self.perf, nm):
            path.chmod(0o755)
        self.log = self.root / "record.log"
        out = subprocess.run(
            ["readelf", "-l", str(prog)], capture_output=True, text=True, check=True,
            env=dict(os.environ, LC_ALL="C"),
        ).stdout
        self.interp = re.search(r"Requesting program interpreter: (.*)\]", out).group(1)

    def run_sh(self, *args, **env):
        # Keep the caller's recording options out of default-value tests.
        full_env = dict(
            LC_ALL="C",
            PERF=str(self.perf),
            RECORD_PERF=str(self.perf),
            DATA="data",
            STUB_LOG=str(self.log),
            PATH=f"{self.perf.parent}{os.pathsep}{os.environ['PATH']}",
            **env,
        )
        return subprocess.run(
            ["bash", "tools/run.sh", *args],
            cwd=self.root,
            env=full_env,
            capture_output=True,
            text=True,
        )

    def records(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    @staticmethod
    def workload(record):
        return record[record.index("--") + 1:]

    def test_loader_prefixes_the_workload(self):
        out = self.run_sh("prog", LOADER="1", ROUNDS="7")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        (record,) = self.records()
        self.assertEqual(self.workload(record), [self.interp, "bin/prog", "7"])

    def test_record_warning_reaches_stderr(self):
        out = self.run_sh("prog", STUB_WARNING="Lost 3 samples")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("Lost 3 samples", out.stderr)

    def test_dso_runs_keep_a_separate_directory_per_recording(self):
        for scenario in ("plain_dso", "newline_dso", "newline_dso"):
            out = self.run_sh("dynamic-corner", SCENARIO=scenario, ROUNDS="3")
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            args = self.workload(self.records()[-1])
            self.assertEqual(args[:-1], ["bin/dynamic-corner", "3", scenario])
            self.assertEqual(Path(args[-1]).parent, self.root / "data")
            self.assertTrue(Path(args[-1]).is_dir())
        self.assertEqual(len({record[-1] for record in self.records()}), 3)

    def test_jit_scenarios_do_not_create_a_plugin_directory(self):
        for scenario in ("jit_fp", "jit_nofp"):
            out = self.run_sh("dynamic-corner", SCENARIO=scenario, ROUNDS="3")
            self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
            self.assertEqual(self.workload(self.records()[-1]), ["bin/dynamic-corner", "3", scenario])
            self.assertFalse(any(p.is_dir() for p in (self.root / "data").iterdir()))

    def test_loader_is_kept_for_fallback_edge_proepi(self):
        out = self.run_sh("fallback-edge", LOADER="1", SCENARIO="proepi")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        (record,) = self.records()
        self.assertEqual(
            self.workload(record), [self.interp, "bin/fallback-edge", "8", "proepi"]
        )
        self.assertEqual(record.count("-e"), 3)
        self.assertIn("dwarf,4096", record)
        out = self.run_sh("fallback-edge", SCENARIO="proepi", STACK="65528")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("dwarf,65528", self.records()[-1])

    def test_stack_dump_short_defaults_to_a_4088_byte_dump(self):
        out = self.run_sh("cfi-edge", SCENARIO="stack_dump_short")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        (record,) = self.records()
        self.assertIn("dwarf,4088", record)
        out = self.run_sh("cfi-edge", SCENARIO="stack_dump_short", STACK="8192")
        self.assertEqual(out.returncode, 2)
        self.assertIn("requires STACK=4088", out.stderr)
        self.assertEqual(len(self.records()), 1)

    def test_unknown_scenario_is_rejected_before_recording(self):
        out = self.run_sh("prog", SCENARIO="no_such_scenario")
        self.assertEqual(out.returncode, 2)
        self.assertIn("Unknown chain check for prog: no_such_scenario", out.stderr)
        self.assertEqual(self.records(), [])

    def test_dwp_scenarios_isolate_buildid_cache(self):
        prog = self.root / "bin" / "prog"
        for name in ("dwp-mixed", "dwp-mixed-loose"):
            shutil.copy(prog, self.root / "bin" / name)
        compare_log = self.root / "compare.log"
        compare_stub = self.root / "tools" / "compare.py"
        compare_stub.unlink()
        compare_stub.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "with open(os.environ['COMPARE_LOG'], 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        )
        compare_stub.chmod(0o755)
        out = self.run_sh(
            "dwp-mixed", "dwp-mixed-loose", SCENARIO="dwp_mixed", COMPARE_LOG=str(compare_log),
        )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        recs = self.records()
        self.assertEqual(len(recs), 2)
        for rec in recs:
            self.assertIn("--no-buildid-cache", rec)
        cmp_calls = [json.loads(line) for line in compare_log.read_text().splitlines()]
        self.assertEqual(len(cmp_calls), 1)
        self.assertIn("--buildid-dir", cmp_calls[0])

        self.log.unlink()
        compare_log.unlink()
        shutil.copy(prog, self.root / "bin" / "compact-mold-compact-split")
        out = self.run_sh("prog", "dwp-mixed", "compact-mold-compact-split", COMPARE_LOG=str(compare_log))
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        recs = self.records()
        self.assertEqual(len(recs), 3)
        self.assertNotIn("--no-buildid-cache", recs[0])
        self.assertIn("--no-buildid-cache", recs[1])
        self.assertIn("--no-buildid-cache", recs[2])
        cmp_calls = [json.loads(line) for line in compare_log.read_text().splitlines()]
        self.assertEqual(len(cmp_calls), 2)
        self.assertIn("data/prog.data", cmp_calls[0])
        self.assertNotIn("--buildid-dir", cmp_calls[0])
        self.assertIn("data/dwp-mixed.data", cmp_calls[1])
        self.assertIn("data/compact-mold-compact-split.data", cmp_calls[1])
        self.assertIn("--buildid-dir", cmp_calls[1])

    def test_default_discovery_skips_foreign_architecture_programs(self):
        out = self.run_sh()
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        recorded = {self.workload(record)[0] for record in self.records()}
        self.assertIn("bin/prog", recorded)
        self.assertNotIn("bin/foreign-prog", recorded)
        self.assertIn("Skipping 1 program(s) built for another architecture", out.stderr)

    def test_default_discovery_fails_when_no_eligible_programs_exist(self):
        foreign = (self.root / "bin" / "foreign-prog").read_bytes()
        for path in (self.root / "bin").iterdir():
            path.unlink()
        out = self.run_sh()
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("No eligible programs found in bin/", out.stderr)
        self.assertEqual(self.records(), [])

        (self.root / "bin" / "libfoo.so").touch()
        (self.root / "bin" / "foreign-prog").write_bytes(foreign)
        out = self.run_sh()
        self.assertEqual(out.returncode, 2, out.stdout + out.stderr)
        self.assertIn("No eligible programs found in bin/", out.stderr)
        self.assertIn("Skipping 1 program(s) built for another architecture", out.stderr)
        self.assertEqual(self.records(), [])

    def test_eh_split_phdr_sstrip_passes_symbol_map(self):
        prog = self.root / "bin" / "prog"
        shutil.copy(prog, self.root / "bin" / "eh-split-phdr-sstrip")
        compare_log = self.root / "compare.log"
        compare_stub = self.root / "tools" / "compare.py"
        compare_stub.unlink()
        compare_stub.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "with open(os.environ['COMPARE_LOG'], 'a', encoding='utf-8') as f:\n"
            "    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        )
        compare_stub.chmod(0o755)
        missing = self.run_sh("eh-split-phdr-sstrip", SCENARIO="mixed_cfi", COMPARE_LOG=str(compare_log))
        self.assertEqual(missing.returncode, 2)
        self.assertIn("eh-split-phdr-sstrip.syms.json", missing.stderr)

        symmap = self.root / "build" / "frame" / "eh-split-phdr-sstrip.syms.json"
        symmap.parent.mkdir(parents=True)
        symmap.write_text("{}\n")
        ok = self.run_sh("eh-split-phdr-sstrip", SCENARIO="mixed_cfi", COMPARE_LOG=str(compare_log))
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        cmp_args = json.loads(compare_log.read_text().splitlines()[-1])
        idx = cmp_args.index("--symbol-map")
        self.assertEqual(cmp_args[idx + 1], "build/frame/eh-split-phdr-sstrip.syms.json")


if __name__ == "__main__":
    unittest.main()
