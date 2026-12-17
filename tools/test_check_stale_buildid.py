# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from check_stale_buildid import check


# Repeat the timestamp to exercise pairing by occurrence.
HEADER = " 1 2.000000000: "
SPIN = HEADER + "  1000 spin (workload)\n"
OTHER = HEADER + "  2000 other (libc.so)\n"
EMPTY = HEADER + "\n\n"
LEAF = HEADER + "\n\t1000 [unknown] (workload)\n\n"
GOOD = HEADER + """
	1000 spin (workload)
	1001 shlib_cb (workload)
	1002 lib_inner (libwork-stale.so)
	1003 lib_outer (libwork-stale.so)
	1004 scenario_shlib (workload)
	1005 main (workload)
	1006 _start (workload)

"""
DEEP = HEADER + "\n" + "".join(f"\t{ip:x} other (libc.so)\n" for ip in range(0x2000, 0x2008)) + "\n"


class StaleBuildIdTest(unittest.TestCase):
    def replay(self, sampled, control, candidate, good=None):
        with tempfile.TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            def save(name, text):
                path = Path(directory) / name
                path.write_text(text)
                return path

            return check(
                save("sampled", sampled),
                save("control", control),
                save("candidate", candidate),
                save("good", good) if good is not None else None,
            )

    def test_unrelated_deep_sample_cannot_mask_new_callers(self):
        stale = LEAF.rstrip() + "\n\t1001 [unknown] (workload)\n\n"
        for good in (None, DEEP + GOOD):
            with self.subTest(cache=good is not None):
                self.assertFalse(self.replay(OTHER + SPIN, DEEP + LEAF, DEEP + stale, good))
                self.assertTrue(self.replay(OTHER + SPIN, DEEP + LEAF, DEEP + LEAF, good))

    def test_changed_address_or_early_stop_in_non_spin_sample(self):
        for changed in (DEEP.replace("2002", "2abc"), EMPTY):
            self.assertFalse(self.replay(SPIN + OTHER, LEAF + DEEP, LEAF + changed))

    def test_empty_control_allows_only_the_unnamed_recorded_ip(self):
        self.assertTrue(self.replay(SPIN, EMPTY, EMPTY, GOOD))
        self.assertTrue(self.replay(SPIN, EMPTY, LEAF, GOOD))
        self.assertFalse(self.replay(SPIN, EMPTY, LEAF.replace("1000", "1001")))
        self.assertFalse(self.replay(SPIN, EMPTY, LEAF.replace("[unknown]", "spin")))

    def test_workload_symbol_fails_even_if_present_in_control(self):
        self.assertFalse(self.replay(SPIN, GOOD, GOOD))

    def test_positive_control_requires_every_recorded_spin_chain(self):
        for bad in (EMPTY, GOOD.replace("lib_inner", "wrong")):
            self.assertFalse(self.replay(SPIN * 2, EMPTY * 2, LEAF * 2, GOOD + bad))

    def test_matching_cache_must_add_callers(self):
        baseline = HEADER + "\n" + "\t1000 [unknown] (workload)\n" * 7
        self.assertFalse(self.replay(SPIN, baseline, baseline, GOOD))

    def test_missing_extra_or_jointly_dropped_samples(self):
        for control, candidate in ((EMPTY, EMPTY * 2), (EMPTY * 2, EMPTY), (EMPTY, EMPTY)):
            with self.assertRaisesRegex(ValueError, "missing"):
                self.replay(SPIN * 2, control, candidate)
        with self.assertRaisesRegex(ValueError, "1 extra"):
            self.replay(SPIN, EMPTY, EMPTY * 2)

    def test_no_spin_samples_or_malformed_replay(self):
        with self.assertRaisesRegex(ValueError, "no samples in spin"):
            self.replay(OTHER, EMPTY, EMPTY)
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            self.replay(SPIN, EMPTY, EMPTY + "bad frame\n")
