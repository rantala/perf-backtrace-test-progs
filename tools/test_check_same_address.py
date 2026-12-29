# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from check_same_address import check, resolve_prefix


def make_dir(tmp, prefix_text=None, range_a="100 0x401000 0x401050\n", range_b="200 0x401000 0x401050\n"):
    directory = Path(tmp)
    (directory / "a.range").write_text(range_a)
    (directory / "b.range").write_text(range_b)
    if prefix_text is not None:
        (directory / "prefix").write_text(prefix_text)
    return directory


def make_samples(prefix):
    exe_a = f"/tmp/{prefix}-a"
    exe_b = f"/tmp/{prefix}-b"
    sampled = {
        ("100", "1.0", 0): [("spin_a", exe_a, 0x401010)],
        ("200", "1.1", 0): [("spin_b", exe_b, 0x401010)],
        ("100", "1.2", 0): [("spin_a", exe_a, 0x401010)],
        ("200", "1.3", 0): [("spin_b", exe_b, 0x401010)],
    }
    full = {
        key: [
            (frames[0][0], frames[0][1], frames[0][2]),
            (f"caller_{'a' if key[0] == '100' else 'b'}", frames[0][1], 0x401100),
            ("main", frames[0][1], 0x401200),
        ]
        for key, frames in sampled.items()
    }
    return sampled, full


class CheckSameAddressTest(unittest.TestCase):
    def test_resolve_prefix_sources_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_dir(tmp)
            self.assertEqual(resolve_prefix(directory, None), "same-address")
            (directory / "prefix").write_text("same-address-debugframe\n")
            self.assertEqual(resolve_prefix(directory, None), "same-address-debugframe")
            self.assertEqual(resolve_prefix(directory, "custom-prefix"), "custom-prefix")
            for bad in ("", "a/b", "..", "../x"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    resolve_prefix(directory, bad)

    @patch("builtins.print")
    @patch("check_same_address.perf_script")
    def test_checks_prefix_and_full_chain(self, perf, _print):
        with tempfile.TemporaryDirectory() as tmp:
            directory = make_dir(tmp, prefix_text="same-address-debugframe\n")
            sampled, full = make_samples("same-address-debugframe")
            perf.side_effect = [(sampled, 0), (full, 0), (full, 0)]
            self.assertTrue(check("perf", directory))

            # Explicit --prefix overrides the prefix file.
            sampled_std, full_std = make_samples("same-address")
            perf.side_effect = [(sampled_std, 0), (full_std, 0), (full_std, 0)]
            self.assertTrue(check("perf", directory, prefix="same-address"))

            # Missing caller/main (e.g. reused table) fails the check.
            broken = {
                key: frames[:1] if key[0] == "200" else frames
                for key, frames in full.items()
            }
            perf.side_effect = [(sampled, 0), (broken, 0), (full, 0)]
            self.assertFalse(check("perf", directory))

            # Reported lost samples fail even when all replayed chains match.
            def with_loss(_perf, _data, style=None, **kwargs):
                if style == "libdw":
                    kwargs["seen_losses"].add(("lost", "1"))
                return (sampled if style is None else full), 0

            perf.side_effect = with_loss
            self.assertFalse(check("perf", directory))

    @patch("builtins.print")
    @patch("check_same_address.perf_script")
    def test_rejects_mismatched_ranges_and_non_overlapping_samples(self, perf, _print):
        with tempfile.TemporaryDirectory() as tmp:
            bad_range = make_dir(tmp, range_b="200 0x401000 0x401060\n")
            with self.assertRaisesRegex(ValueError, "identical code ranges"):
                check("perf", bad_range)

        with tempfile.TemporaryDirectory() as tmp:
            directory = make_dir(tmp)
            exe_a = "/tmp/same-address-a"
            exe_b = "/tmp/same-address-b"
            disjoint = {
                ("100", "1.0", 0): [("spin_a", exe_a, 0x401010)],
                ("100", "1.1", 0): [("spin_a", exe_a, 0x401010)],
                ("200", "2.0", 0): [("spin_b", exe_b, 0x401010)],
                ("200", "2.1", 0): [("spin_b", exe_b, 0x401010)],
            }
            perf.side_effect = [(disjoint, 0)]
            with self.assertRaisesRegex(ValueError, "overlap"):
                check("perf", directory)


if __name__ == "__main__":
    unittest.main()
