# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Runtime symbol formats and same-sample jitdump comparisons."""

import io
import struct
import unittest
from contextlib import redirect_stdout

from check_jitdump import check_dump
from compare import JIT_CHAINS, jit_function, landmark_function, report_jit


class DumpTest(unittest.TestCase):
    @staticmethod
    def dump(order="<", code=b"x", version=1, flags=0):
        header = struct.pack(order + "6I2Q", 0x4A695444, version, 40, 62, 0, 123, 1, flags)
        data = bytearray(header)
        for i, method in enumerate((b"wasmSpin", b"wasmInner", b"wasmOuter")):
            payload = method + b"\0" + code
            data += struct.pack(order + "IIQIIQQQQ", 0, 56 + len(payload), 1, 123, 123, 0, i, 1, i)
            data += payload
        return bytes(data)

    def test_loads_in_both_byte_orders(self):
        for order in ("<", ">"):
            check_dump("wasmtime", self.dump(order))
            check_dump("wasmtime", self.dump(order, flags=1))

    def test_unsupported_version_and_reserved_flags(self):
        for order in ("<", ">"):
            with self.assertRaisesRegex(ValueError, "version"):
                check_dump("wasmtime", self.dump(order, version=2))
            for flags in (2, 1 << 63):
                with self.assertRaisesRegex(ValueError, "flags"):
                    check_dump("wasmtime", self.dump(order, flags=flags))

    def test_missing_function_or_code_bytes(self):
        with self.assertRaisesRegex(ValueError, "missing JIT methods: wasmInner"):
            check_dump("wasmtime", self.dump().replace(b"wasmInner", b"wasmOther"))
        with self.assertRaisesRegex(ValueError, "missing code bytes"):
            check_dump("wasmtime", self.dump(code=b""))

    def test_incomplete_dump_and_zero_size_record(self):
        data = self.dump()
        for bad in (b"", data[:39], data[:45], data[:-1], data[:44] + bytes(4) + data[48:]):
            with self.assertRaises(ValueError):
                check_dump("wasmtime", bad)


class RuntimeTest(unittest.TestCase):
    def test_native_worker_and_resume_symbols(self):
        for symbol, expected in (
            ("Main_zdwghcSpin_info", "ghcSpin"),
            ("Main_ghcInner_info", "ghcInner"),
            ("Main_ghcOuter_closure", "Main_ghcOuter_closure"),
            ("$s4main9swiftSpinys6UInt32VADF", "swiftSpin"),
            ("$s4main10swiftInnerys6UInt32VADYaFTY1_", "swiftInner"),
        ):
            with self.subTest(symbol=symbol):
                self.assertEqual(landmark_function((symbol, "program", None)), expected)

    def test_only_generated_workload_methods_match(self):
        cases = {
            "wasmtime": ("wasmSpin", "wasmInner", "wasmOuter"),
            "dotnet": (
                "uint32 [Workload] Workload::DotnetSpin(uint32)[Optimized]",
                "uint32 [Workload] Workload::DotnetInner(uint32)[Optimized]",
                "uint32 [Workload] Workload::DotnetOuter(int32)[Optimized]",
            ),
            "julia": ("julia_juliaSpin_29", "julia_juliaInner_26", "julia_juliaOuter_23"),
            "erlang": ("perf_workload:spin/2", "perf_workload:inner/1", "perf_workload:outer/2"),
        }
        for runtime, symbols in cases.items():
            pattern, expected = JIT_CHAINS[runtime]
            for symbol, name in zip(symbols, expected, strict=True):
                with self.subTest(symbol=symbol):
                    frame = (symbol, "/tmp/jitted-123-45.so", None)
                    self.assertEqual(jit_function(frame, pattern), name)
                    self.assertIsNone(jit_function((symbol, "perf-123.map", None), pattern))
        for runtime, symbol in (
            ("julia", "jfptr_juliaSpin_30"),
            ("erlang", "perf_workload:spin/2-CodeInfoPrologue"),
            ("wasmtime", "wasmSpinHelper"),
        ):
            frame = (symbol, "jitted-123-45.so", None)
            self.assertIsNone(jit_function(frame, JIT_CHAINS[runtime][0]))

    def setUp(self):
        self.key = ("123", "1.234567890", 0)
        self.raw = {self.key: [("[unknown]", "[anon]", 0x401000)]}
        self.leaf = ("wasmSpin", "jitted-123-1.so", 0x401000)
        self.injected = {self.key: [self.leaf]}
        self.empty = {self.key: []}

    def report(self, raw, injected):
        out = io.StringIO()
        with redirect_stdout(out):
            ok = report_jit(
                "wasmtime", self.raw, self.injected, {"libdw": (raw, 0)}, {"libdw": (injected, 0)}
            )
        return ok, out.getvalue()

    def test_empty_chains_still_count_sampled_ips(self):
        ok, text = self.report(self.empty, self.empty)
        self.assertTrue(ok)
        self.assertIn("inner 0/1, outer 0/1, leaf 0/1", text)

    def test_injection_must_preserve_all_samples_before_selecting_leaves(self):
        # A second sample at the same time is dropped, then misreported
        # outside the hot loop. The surviving leaf alone must not suffice.
        other = (*self.key[:2], 1)
        self.raw[other] = self.raw[self.key]
        self.assertFalse(self.report(self.raw, self.injected)[0])
        self.injected[other] = [("startup", "runtime", 0x402000)]
        self.assertFalse(self.report(self.raw, self.injected)[0])
        del self.raw[other]
        self.assertFalse(self.report(self.raw, self.injected)[0])

    def test_wrong_order_does_not_count_outer(self):
        outer = ("wasmOuter", "jitted-123-3.so", None)
        inner = ("wasmInner", "jitted-123-2.so", None)
        ok, text = self.report(self.raw, {self.key: [self.leaf, outer, inner]})
        self.assertTrue(ok)
        self.assertIn("inner 0/1, outer 0/1, leaf 1/1", text)

    def test_missing_reports_and_mismatched_raw_ips_fail(self):
        self.assertFalse(self.report({}, self.empty)[0])
        self.assertFalse(self.report(self.empty, {})[0])
        self.raw[self.key] = [("[unknown]", "[anon]", 0x401001)]
        self.assertFalse(self.report(self.empty, self.empty)[0])
        self.raw = self.injected.copy()
        self.assertFalse(self.report(self.empty, self.empty)[0])
        self.raw.clear()
        self.assertFalse(self.report(self.empty, self.empty)[0])
