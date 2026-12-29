# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import re
import shlex
import unittest
from pathlib import Path

import compare

ROOT = Path(__file__).resolve().parent.parent

# Scenarios that run.sh accepts but checks without compare.py --scenario
# (namespace recordings are checked against their recorded mapping ranges).
RUN_SH_ONLY = {"namespace_hops", "namespace_single"}


def tables():
    return (
        set(compare.SCENARIOS)
        | set(compare.LANDMARK_SCENARIOS)
        | set(compare.BOUNDED_STOP_SCENARIOS)
    )


def run_sh_scenarios():
    text = (ROOT / "tools" / "run.sh").read_text(encoding="utf-8")
    match = re.search(r"case \$p:\$SCENARIO in(.*?)\) ;;", text, re.S)
    if match is None:
        raise AssertionError("scenario case list not found in tools/run.sh")
    return {scenario for _, scenario in re.findall(r"([A-Za-z0-9_*.\-]+):([a-z0-9_]+)", match.group(1))}


def runner_scenarios(text):
    """Read compare.py arguments, including run-entry-start.sh's point loop."""
    scenarios = set()
    for line in text.replace("\\\n", " ").splitlines():
        if "tools/compare.py" not in line or "--scenario" not in line:
            continue
        words = shlex.split(line, comments=True)
        if not any(w in ("tools/compare.py", "./tools/compare.py") for w in words):
            continue
        if "--scenario" not in words:
            continue
        value = words[words.index("--scenario") + 1]
        if value == "$scenario":
            loop = re.search(r"^\s*for point in (.+?); do\s+scenario=\$\{point%%:\*\}", text, re.M)
            if not loop:
                raise AssertionError("cannot resolve --scenario $scenario")
            scenarios.update(point.split(":")[0] for point in shlex.split(loop[1]))
        else:
            scenarios.add(value)
    return scenarios


class ScenarioTablesTest(unittest.TestCase):
    def test_tables_are_disjoint_and_auxiliary_sets_reference_them(self):
        exact = set(compare.SCENARIOS)
        landmark = set(compare.LANDMARK_SCENARIOS)
        bounded = set(compare.BOUNDED_STOP_SCENARIOS)
        self.assertFalse(exact & landmark)
        self.assertFalse(exact & bounded)
        self.assertFalse(landmark & bounded)
        all_scenarios = exact | landmark | bounded
        self.assertLessEqual(set(compare.KNOWN_DIVERGENCES), all_scenarios)
        self.assertLessEqual(compare.EXACT_SCENARIOS, all_scenarios)
        self.assertLessEqual(compare.INLINE_SCENARIOS, all_scenarios)
        self.assertLessEqual(compare.REQUIRED_LANDMARK_SCENARIOS, landmark)
        self.assertLessEqual(compare.MULTI_THREAD_SCENARIOS, landmark)
        self.assertLessEqual(set(compare.ANON_FRAME_POSITIONS), exact)
        self.assertLessEqual(set(compare.EMPTY_CHAIN_DIVERGENCES), bounded)
        self.assertLessEqual(set(compare.BOUNDED_STOP_MIN_FRAMES), bounded)

    def test_readme_lists_all_required_landmark_scenarios(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        match = re.search(r"^- Landmarks:.*?fail when a", readme, re.M | re.S)
        self.assertIsNotNone(match, "Landmarks bullet not found in README.md")
        listed = set(re.findall(r"`([a-z0-9_]+)`", match.group(0)))
        self.assertEqual(listed, compare.REQUIRED_LANDMARK_SCENARIOS)

    def test_run_sh_scenarios_exist_in_compare_tables(self):
        self.assertLessEqual(run_sh_scenarios() - RUN_SH_ONLY, tables())

    def test_every_table_scenario_has_a_runner(self):
        runners = run_sh_scenarios()
        for path in (ROOT / "tools").glob("run-*.sh"):
            runners.update(runner_scenarios(path.read_text(encoding="utf-8")))
        self.assertEqual(runners - RUN_SH_ONLY, tables())

    def test_only_compare_scenario_arguments_count(self):
        script = """
# python3 tools/compare.py --scenario uprobe_entry
python3 tools/compare.py --scenario uretprobe uprobe_entry.data
python3 tools/compare.py entry_start.data  # --scenario entry_start
"""
        self.assertEqual(runner_scenarios(script), {"uretprobe"})

    def test_every_scenario_is_mentioned_in_readme(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for scenario in sorted(tables() | RUN_SH_ONLY):
            with self.subTest(scenario=scenario):
                # Require a runnable SCENARIO= command or a backticked
                # name, not a bare word in unrelated prose.
                self.assertRegex(
                    readme,
                    rf"(?:SCENARIO={re.escape(scenario)}\b|`{re.escape(scenario)}`)",
                )


if __name__ == "__main__":
    unittest.main()
