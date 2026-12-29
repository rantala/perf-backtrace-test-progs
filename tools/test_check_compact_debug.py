# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import unittest

from compare import UNPARSED

from check_compact_debug import (
    CALLER_FRAMES,
    EXPECTED_CHAIN,
    EXPECTED_FILES,
    VARIANTS,
    check_compact_group,
    check_unwinder_parity,
    select_keys_by_ip,
)


def make_chain(leaf_line=27, caller_lines=None, dso="/bin/compact-mold-control"):
    defaults = {
        "compact_v4_inner": "inline_chain.h:11",
        "compact_v4_outer": "unit_v4.c:12",
        "compact_v4_caller": "unit_v4.c:17",
        "compact_main_inner": "main.c:36",
        "compact_main_outer": "main.c:41",
        "main": "main.c:73",
    }
    if caller_lines:
        defaults.update(caller_lines)
    chain = [("compact_leaf", dso, f"main.c:{leaf_line}")]
    for sym in CALLER_FRAMES:
        chain.append((sym, dso, defaults[sym]))
    return chain


class CheckCompactDebugTest(unittest.TestCase):
    def setUp(self):
        self.key = ("1", "1.0", 0)
        self.ip_range = (0x401000, 0x401040)
        self.sampled = {
            v: {self.key: [("[unknown]", f"/bin/compact-mold-{v}", 0x401010)]}
            for v in VARIANTS
        }
        self.keys = {v: [self.key] for v in VARIANTS}
        self.parsed = {
            v: {self.key: make_chain(dso=f"/bin/compact-mold-{v}")}
            for v in VARIANTS
        }

    def test_select_keys_by_ip_keeps_unknown_samples(self):
        sampled = {
            ("1", "1.0", 0): [("[unknown]", "/bin/x", 0x401010)],
            ("1", "1.0", 1): [("other", "/bin/x", 0x402000)],
            ("1", "1.0", 2): [],
        }
        self.assertEqual(select_keys_by_ip(sampled, self.ip_range), [("1", "1.0", 0)])

    def test_check_unwinder_parity_fails_empty_and_missing_caller(self):
        good = {self.key: [("compact_leaf", "/bin/x", ""), ("compact_v4_caller", "/bin/x", ""), ("main", "/bin/x", "")]}
        self.assertTrue(check_unwinder_parity("control", "libdw", self.sampled["control"], good, [self.key]))
        self.assertFalse(check_unwinder_parity("control", "libdw", self.sampled["control"], {self.key: []}, [self.key]))
        self.assertFalse(check_unwinder_parity("control", "libdw", self.sampled["control"], {}, [self.key]))
        self.assertFalse(check_unwinder_parity("control", "libdw", self.sampled["control"], good, []))
        # <unparsed> frames after main, extra replay keys, and unparsed sampled IPs must fail.
        with_unparsed = {self.key: [*good[self.key], (UNPARSED, "garbage", 0x401999)]}
        self.assertFalse(check_unwinder_parity("control", "libdw", self.sampled["control"], with_unparsed, [self.key]))
        extra = {**good, ("1", "2.0", 0): [("other", "/bin/x", 0x402000)]}
        self.assertFalse(check_unwinder_parity("control", "libdw", self.sampled["control"], extra, [self.key]))
        bad_sampled = {self.key: [(UNPARSED, "garbage", 0x401010)]}
        self.assertFalse(check_unwinder_parity("control", "libdw", bad_sampled, good, [self.key]))

    def test_check_compact_group_passes_when_all_variants_match(self):
        self.assertTrue(check_compact_group("llvm", self.sampled, self.parsed, self.keys))

    def test_check_compact_group_rejects_line_and_control_mutations(self):
        bad_caller = dict(self.parsed)
        bad_caller["compact-split"] = {self.key: make_chain(caller_lines={"compact_v4_inner": "inline_chain.h:99"})}
        self.assertFalse(check_compact_group("llvm", self.sampled, bad_caller, self.keys))

        bad_leaf = dict(self.parsed)
        bad_leaf["compact"] = {self.key: make_chain(leaf_line=99)}
        self.assertFalse(check_compact_group("llvm", self.sampled, bad_leaf, self.keys))

        extra = dict(self.parsed)
        extra["split"] = dict(self.parsed["split"])
        extra["split"][("1", "2.0", 0)] = []
        self.assertFalse(check_compact_group("llvm", self.sampled, extra, self.keys))

        missing = dict(self.parsed)
        missing["compact"] = {}
        self.assertFalse(check_compact_group("llvm", self.sampled, missing, self.keys))

        bad_ctrl = dict(self.parsed)
        bad_ctrl["control"] = {self.key: make_chain(caller_lines={"compact_v4_inner": "wrong.h:11"})}
        self.assertFalse(check_compact_group("llvm", self.sampled, bad_ctrl, self.keys))

        # Identical wrong/swapped lines across control and all variants must fail.
        for label, leaf_line, caller_lines in (
            ("swapped_main_inlines", 27, {"compact_main_inner": "main.c:41", "compact_main_outer": "main.c:36"}),
            ("wrong_v4_line", 27, {"compact_v4_outer": "unit_v4.c:99"}),
            ("leaf_before_body", 23, None),
            ("leaf_after_body", 33, None),
        ):
            with self.subTest(consistent_bad=label):
                bad_all = {
                    v: {self.key: make_chain(leaf_line=leaf_line, caller_lines=caller_lines, dso=f"/bin/compact-mold-{v}")}
                    for v in VARIANTS
                }
                self.assertFalse(check_compact_group("llvm", self.sampled, bad_all, self.keys))

        self.assertEqual(EXPECTED_CHAIN[0], "compact_leaf")
        self.assertEqual(set(EXPECTED_FILES), set(EXPECTED_CHAIN))

    def test_check_compact_group_compares_leaf_srclines_by_offset(self):
        k1 = ("1", "1.0", 0)
        k2 = ("1", "2.0", 0)

        # Swapped srcline at a shared offset must fail even if valid at another offset.
        sampled = {
            v: {k1: [("compact_leaf", f"/bin/compact-mold-{v}", 0x401010)]}
            for v in VARIANTS
        }
        sampled["control"][k2] = [("compact_leaf", "/bin/compact-mold-control", 0x401020)]
        parsed = {
            v: {k1: make_chain(leaf_line=29 if v == "control" else 28, dso=f"/bin/compact-mold-{v}")}
            for v in VARIANTS
        }
        parsed["control"][k2] = make_chain(leaf_line=28, dso="/bin/compact-mold-control")
        keys = {v: sorted(sampled[v]) for v in VARIANTS}
        self.assertFalse(check_compact_group("llvm", sampled, parsed, keys))

        # Matching shared offset plus an extra valid unshared offset passes.
        parsed_ok = {
            v: {k1: make_chain(leaf_line=29, dso=f"/bin/compact-mold-{v}")}
            for v in VARIANTS
        }
        parsed_ok["control"][k2] = make_chain(leaf_line=28, dso="/bin/compact-mold-control")
        sampled_extra = {v: dict(sampled[v]) for v in VARIANTS}
        parsed_extra = {v: dict(parsed_ok[v]) for v in VARIANTS}
        sampled_extra["compact"][k2] = [("compact_leaf", "/bin/compact-mold-compact", 0x401030)]
        parsed_extra["compact"][k2] = make_chain(leaf_line=30, dso="/bin/compact-mold-compact")
        keys_extra = {v: sorted(sampled_extra[v]) for v in VARIANTS}
        self.assertTrue(check_compact_group("llvm", sampled_extra, parsed_extra, keys_extra))

        # Unshared offset with wrong filename or out-of-range/caller line fails.
        parsed_bad_file = {v: dict(parsed_extra[v]) for v in VARIANTS}
        parsed_bad_file["compact"] = dict(parsed_extra["compact"])
        parsed_bad_file["compact"][k2] = [
            ("compact_leaf", "/bin/compact-mold-compact", "wrong.c:30"),
            *parsed_extra["compact"][k2][1:],
        ]
        self.assertFalse(check_compact_group("llvm", sampled_extra, parsed_bad_file, keys_extra))
        for bad_line in (1, 23, 33, 36, 73):
            with self.subTest(bad_line=bad_line):
                parsed_bad_line = {v: dict(parsed_extra[v]) for v in VARIANTS}
                parsed_bad_line["compact"] = dict(parsed_extra["compact"])
                parsed_bad_line["compact"][k2] = make_chain(
                    leaf_line=bad_line, dso="/bin/compact-mold-compact"
                )
                self.assertFalse(check_compact_group("llvm", sampled_extra, parsed_bad_line, keys_extra))

        # Inconsistent srcline at an unshared offset fails.
        k3 = ("1", "3.0", 0)
        sampled_inc = {v: dict(sampled_extra[v]) for v in VARIANTS}
        parsed_inc = {v: dict(parsed_extra[v]) for v in VARIANTS}
        sampled_inc["compact"][k3] = [("compact_leaf", "/bin/compact-mold-compact", 0x401030)]
        parsed_inc["compact"][k3] = make_chain(leaf_line=31, dso="/bin/compact-mold-compact")
        self.assertFalse(
            check_compact_group("llvm", sampled_inc, parsed_inc, {v: sorted(sampled_inc[v]) for v in VARIANTS})
        )

        # Zero overlapping leaf offsets fails.
        sampled_disjoint = {v: dict(sampled[v]) for v in VARIANTS}
        sampled_disjoint["compact"] = {k1: [("compact_leaf", "/bin/compact-mold-compact", 0x401030)]}
        self.assertFalse(check_compact_group("llvm", sampled_disjoint, parsed_ok, keys))

        # Different leaf start addresses match when relative offsets agree.
        leaf_starts = {v: 0x401000 for v in VARIANTS}
        leaf_starts["compact"] = 0x501000
        sampled_rel = {v: dict(sampled[v]) for v in VARIANTS}
        sampled_rel["compact"] = {k1: [("compact_leaf", "/bin/compact-mold-compact", 0x501010)]}
        self.assertTrue(check_compact_group("llvm", sampled_rel, parsed_ok, keys, leaf_starts=leaf_starts))
        parsed_rel_bad = {v: dict(parsed_ok[v]) for v in VARIANTS}
        parsed_rel_bad["compact"] = {k1: make_chain(leaf_line=28, dso="/bin/compact-mold-compact")}
        self.assertFalse(check_compact_group("llvm", sampled_rel, parsed_rel_bad, keys, leaf_starts=leaf_starts))

        # Inconsistent control srclines at the same offset fail.
        sampled_ctrl = {v: dict(sampled[v]) for v in VARIANTS}
        sampled_ctrl["control"][k2] = [("compact_leaf", "/bin/compact-mold-control", 0x401010)]
        self.assertFalse(check_compact_group("llvm", sampled_ctrl, parsed_ok, keys))
