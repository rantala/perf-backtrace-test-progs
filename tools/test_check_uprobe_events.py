# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from check_uprobe_events import check_events, event_matches, main, parse_event_script

ROOT = Path(__file__).resolve().parent.parent


class CheckUprobeEventsTest(unittest.TestCase):
    def test_event_matches_plain_and_modified_names(self):
        self.assertTrue(event_matches("g:mid_ret", "g:mid_ret"))
        self.assertTrue(event_matches("g:mid_ret/period=1,call-graph=no/", "g:mid_ret"))
        self.assertFalse(event_matches("g:mid_ret_extra", "g:mid_ret"))
        self.assertFalse(event_matches("cycles:u", "g:mid_ret"))

    def test_parse_event_script_rejects_unrecognized_line(self):
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            parse_event_script("not a sample line\n")

    def test_check_events_uretprobe_and_entry(self):
        uret_ok = (
            "cycles:u: 401000 spin (/bin/uprobe-workload)\n"
            "g:mid_ret: 401100 uprobe_outer (/bin/uprobe-workload)\n"
            "g:mid_ret/period=1,call-graph=no/: 401100 uprobe_outer (/bin/uprobe-workload)\n"
        )
        with redirect_stdout(io.StringIO()):
            self.assertTrue(check_events("uret.data", "g:mid_ret", 2, uret_ok, symbol="uprobe_outer"))
            self.assertFalse(check_events("uret.data", "g:mid_ret", 3, uret_ok, symbol="uprobe_outer"))
            self.assertFalse(
                check_events(
                    "uret.data", "g:mid_ret", 2,
                    "cycles:u: 401000 spin (/bin/uprobe-workload)\n",
                    symbol="uprobe_outer",
                )
            )
            self.assertFalse(
                check_events(
                    "uret.data", "g:mid_ret", 2,
                    uret_ok.replace("uprobe_outer", "main", 1),
                    symbol="uprobe_outer",
                )
            )

            entry_ok = "g:target: 401200 uprobe_target (/bin/uprobe-workload)\n" * 40
            self.assertTrue(
                check_events("entry.data", "g:target", 40, entry_ok, symbol="uprobe_target", exact_total=True)
            )
            self.assertFalse(
                check_events(
                    "entry.data", "g:target", 40,
                    "g:target: 401200 uprobe_target (/bin/uprobe-workload)\n",
                    symbol="uprobe_target", exact_total=True,
                )
            )
            self.assertFalse(
                check_events(
                    "entry.data", "g:target", 40,
                    entry_ok + "cycles:u: 401000 spin (/bin/uprobe-workload)\n",
                    symbol="uprobe_target", exact_total=True,
                )
            )
            self.assertFalse(
                check_events(
                    "entry.data", "g:target", 40,
                    entry_ok.replace("uprobe_target", "uprobe_loop", 1),
                    symbol="uprobe_target", exact_total=True,
                )
            )

    def test_main_rejects_lost_samples(self):
        fake = subprocess.CompletedProcess(
            args=["perf"],
            returncode=0,
            stdout="g:target: 401200 uprobe_target (/bin/uprobe-workload)\n",
            stderr="Warning: Processed 2 samples and lost 50.00%!\n",
        )
        with (
            patch("check_uprobe_events.subprocess.run", return_value=fake),
            patch("sys.stderr", io.StringIO()),
        ):
            self.assertEqual(
                main(["--event", "g:target", "--expected", "1", "entry.data"]),
                1,
            )

    def test_run_uprobe_sh_validates_event_counts(self):
        stub = r"""#!/usr/bin/env python3
import os
import re
import sys
from pathlib import Path

args = sys.argv[1:]
probes_file = Path(os.environ["PROBES_FILE"])


def load_probes():
    if not probes_file.exists():
        return set()
    return {line for line in probes_file.read_text().splitlines() if line}


def save_probes(probes):
    probes_file.write_text("\n".join(sorted(probes)) + ("\n" if probes else ""))


if args[0] == "probe":
    probes = load_probes()
    if "-a" in args:
        lhs, rhs = args[args.index("-a") + 1].split("=", 1)
        if rhs.endswith("%return"):
            group, ev = lhs.split(":", 1)
            ev = re.sub(r"__+", "_", ev) + "__return"
            lhs = f"{group}:{ev}"
        probes.add(lhs)
        save_probes(probes)
        sys.exit(0)
    if "-d" in args:
        ev = args[args.index("-d") + 1]
        if ev not in probes:
            print(f"probe not found: {ev}", file=sys.stderr)
            sys.exit(1)
        probes.remove(ev)
        save_probes(probes)
        sys.exit(0)
    sys.exit(2)
if args[0] == "record":
    probes = load_probes()
    for i, arg in enumerate(args):
        if arg == "-e" and i + 1 < len(args):
            base = args[i + 1].split("/", 1)[0]
            if base.startswith("uprobe_test:") and base not in probes:
                print(f"event syntax error: {base} not found", file=sys.stderr)
                sys.exit(1)
    Path(args[args.index("-o") + 1]).touch()
    sys.exit(0)
assert args[0] == "script"
data = args[args.index("-i") + 1]
fields = args[args.index("-F") + 1]
mode = os.environ["STUB_MODE"]
if fields == "event,ip,sym,dso":
    if ".uretprobe." in data:
        print("cycles:u: 401000 spin (/bin/uprobe-workload)")
        n = 0 if mode == "no_ret" else 2
        for _ in range(n):
            print("uprobe_test:uprobe_workload_mid__return/period=1,call-graph=no/: 401100 uprobe_outer (/bin/uprobe-workload)")
    else:
        n = 1 if mode == "short_entry" else 40
        for _ in range(n):
            print("uprobe_test:uprobe_workload_target: 401200 uprobe_target (/bin/uprobe-workload)")
    sys.exit(0)
if ".uretprobe." in data:
    names = ["spin", "uprobe_mid", "uprobe_outer", "main"]
else:
    names = ["uprobe_target", "uprobe_loop", "main"]
if "--hide-call-graph" in args:
    print(f"134 1.010000000:    401000 {names[0]} (/bin/uprobe-workload)")
else:
    print("134 1.010000000:")
    for i, name in enumerate(names):
        print(f"    {0x401000 + i * 0x10:x} {name} (/bin/uprobe-workload)")
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bin").mkdir()
            (root / "tools").mkdir()
            workload = root / "bin" / "uprobe-workload"
            workload.touch()
            workload.chmod(0o755)
            for name in ("run-uprobe.sh", "check_uprobe_events.py", "compare.py"):
                (root / "tools" / name).symlink_to(ROOT / "tools" / name)
            perf = root / "perf"
            perf.write_text(stub)
            perf.chmod(0o755)
            for mode, want_rc, want_text in (
                ("ok", 0, "2/2 events"),
                ("no_ret", 1, "0/2 events"),
                ("short_entry", 1, "1/40 events"),
            ):
                with self.subTest(mode=mode):
                    probes_file = root / f"probes-{mode}.txt"
                    env = dict(
                        os.environ,
                        PERF=str(perf),
                        PROBE_PERF=str(perf),
                        RECORD_PERF=str(perf),
                        PROBES_FILE=str(probes_file),
                        DATA=str(root / f"data-{mode}"),
                        GROUP="uprobe_test",
                        ROUNDS="2",
                        STUB_MODE=mode,
                    )
                    res = subprocess.run(
                        ["bash", "tools/run-uprobe.sh", "uprobe-workload"],
                        cwd=root,
                        env=env,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(res.returncode, want_rc, res.stdout + res.stderr)
                    self.assertIn(want_text, res.stdout)
                    self.assertEqual(probes_file.read_text(), "")
            bad_rounds = subprocess.run(
                ["bash", "tools/run-uprobe.sh", "uprobe-workload"],
                cwd=root,
                env=dict(os.environ, PERF=str(perf), ROUNDS="0"),
                capture_output=True,
                text=True,
            )
            self.assertEqual(bad_rounds.returncode, 2)
            self.assertIn("ROUNDS must be a positive integer", bad_rounds.stderr)

    def test_run_uprobe_sh_passes_record_perf_to_offset_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bin").mkdir()
            (root / "tools").mkdir()
            for name in ("uprobe-workload", "uprobe-workload-lld"):
                path = root / "bin" / name
                path.touch()
                path.chmod(0o755)
            (root / "tools" / "run-uprobe.sh").symlink_to(ROOT / "tools" / "run-uprobe.sh")
            offset_log = root / "offset.log"
            offset_stub = root / "tools" / "check_uprobe_offset.py"
            offset_stub.write_text(
                "import os, sys\n"
                "from pathlib import Path\n"
                "Path(os.environ['OFFSET_LOG']).write_text(' '.join(sys.argv[1:]))\n"
                "sys.exit(99)\n"
            )
            env = dict(
                os.environ,
                PERF=str(root / "replay-perf"),
                RECORD_PERF=str(root / "record-perf"),
                OFFSET_LOG=str(offset_log),
            )
            res = subprocess.run(
                ["bash", "tools/run-uprobe.sh", "uprobe-workload", "uprobe-workload-lld"],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 99, res.stdout + res.stderr)
            self.assertEqual(
                offset_log.read_text(),
                f"--perf {root / 'record-perf'} bin/uprobe-workload bin/uprobe-workload-lld",
            )


if __name__ == "__main__":
    unittest.main()
