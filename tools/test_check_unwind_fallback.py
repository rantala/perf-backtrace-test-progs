# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import unittest
from unittest.mock import patch

from check_unwind_fallback import check_fallback
from compare import UNPARSED


class CheckUnwindFallbackTest(unittest.TestCase):
    @patch("builtins.print")
    def test_check_fallback_behavior(self, _print):
        k1 = ("1", "1.0", 0)
        k2 = ("1", "1.1", 0)
        leaf = [("spin", "/tmp/p", 0x401000)]
        full = [("spin", "/tmp/p", 0x401000), ("main", "/tmp/p", 0x401100)]
        full_bad_ip = [("spin", "/tmp/p", 0x401000), ("main", "/tmp/p", 0x401199)]

        # Empty first falls through to second; nonempty 1-frame first is kept.
        first = {k1: [], k2: leaf}
        second = {k1: full, k2: full}
        combo = {k1: full, k2: leaf}
        self.assertTrue(check_fallback("p", "libunwind", "libdw", first, second, combo))
        self.assertTrue(
            check_fallback("p", "libunwind", "libdw", first, second, combo, require_fallback=True)
        )

        # --require-fallback fails when fallback was never exercised.
        all_kept = {k1: leaf, k2: leaf}
        self.assertTrue(check_fallback("p", "libunwind", "libdw", all_kept, second, all_kept))
        self.assertFalse(
            check_fallback("p", "libunwind", "libdw", all_kept, second, all_kept, require_fallback=True)
        )

        # Both backends empty must fail even when combo is also empty.
        self.assertFalse(check_fallback("p", "libunwind", "libdw", {k1: []}, {k1: []}, {k1: []}))
        self.assertFalse(
            check_fallback("p", "libunwind", "libdw", {k1: [], k2: leaf}, {k1: [], k2: full}, {k1: [], k2: leaf})
        )

        # Wrong IP on a matched symbol name fails.
        self.assertFalse(check_fallback("p", "libunwind", "libdw", first, second, {k1: full_bad_ip, k2: leaf}))
        # Falling through when first emitted a frame fails.
        self.assertFalse(check_fallback("p", "libunwind", "libdw", first, second, {k1: full, k2: full}))
        # Not falling through when first was empty fails.
        self.assertFalse(check_fallback("p", "libunwind", "libdw", first, second, {k1: [], k2: leaf}))
        # Unparsed frame or missing sample fails.
        bad = {k1: [(UNPARSED, "bad", 0x1)], k2: leaf}
        self.assertFalse(check_fallback("p", "libunwind", "libdw", first, second, bad))
        self.assertFalse(check_fallback("p", "libunwind", "libdw", first, second, {k1: full}))
        self.assertFalse(check_fallback("p", "libunwind", "libdw", {}, {}, {}))


if __name__ == "__main__":
    unittest.main()
