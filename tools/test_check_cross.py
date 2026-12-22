# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import unittest
from unittest.mock import patch

from check_cross import (
    check_riscv_helpers,
    check_riscv_zcmp,
    i386_referenced_addrs,
    inlined_subroutines_in_functions,
    riscv_cj_offset,
    riscv_instructions,
    riscv_jump_target,
    zcmp_pair_insn,
    zcmt_insn,
)

# Linked bytes from GCC and Clang, relaxed and not. __riscv_save_0 aliases
# __riscv_save_1 at the same address; the checker must still demand _1.
RELAXED = (0x9DC, bytes.fromhex("ef0200052a84eff03ff82295bda0"), 0xA2C, 0xA56)
GCC_UNRELAXED = (
    0xA3C,
    bytes.fromhex("17030000e702e3052a8497000000e78040f722951703000067004307"),
    0xA9A,
    0xAC4,
)
CLANG_UNRELAXED = (
    0xA3C,
    bytes.fromhex("97020000e782e2052a8497000000e78040f722951703000067004307"),
    0xA9A,
    0xAC4,
)

ZCMP = bytes.fromhex("52b80144ef00600052be")
ZCMP_AT = 0x10198
SPIN_AT = 0x101A2
GCC_ARCH = "rv64i2p1_m2p0_a2p1_f2p2_d2p2_zicsr2p0_zmmul1p0_zca1p0"
CLANG_ARCH = (
    "rv64i2p1_m2p0_a2p1_f2p2_d2p2_zicsr2p0_zmmul1p0_"
    "zaamo1p0_zalrsc1p0_zca1p0_zcmp1p0"
)


def jump_target(pc, blob, rd):
    code = bytes.fromhex(blob)
    return riscv_jump_target(list(riscv_instructions("fixture", pc, code)), rd)


def helper_symbols(start, code, save, restore):
    return {
        "riscv_save_restore": (start, start + len(code)),
        "__riscv_save_1": (save, save + 8),
        "__riscv_restore_1": (restore, restore + 8),
    }


def zcmp_symbols(start=ZCMP_AT, spin=SPIN_AT):
    return {"riscv_zcmp": (start, start + len(ZCMP)), "spin": (spin, spin + 6)}


def readelf_info(arch, untagged=False):
    symbol = ""
    if untagged:
        symbol = "     1: 0000000000000001     0 NOTYPE  LOCAL  DEFAULT  ABS riscv_zcmp_untagged\n"
    return f'Symbol table\n{symbol}  Tag_RISCV_arch: "{arch}"\n'


class I386CrossCheckTest(unittest.TestCase):
    def test_i386_referenced_addrs_pie_and_non_pie(self):
        pie = """
    1998:\tcall   1530 <__x86.get_pc_thunk.bx>
    199d:\tadd    $0x260b,%ebx
    1a0a:\tlea    -0x2868(%ebx),%eax
    1a1f:\tlea    -0x2148(%ebx),%eax
"""
        addrs = i386_referenced_addrs(pie)
        self.assertIn(0x1740, addrs)
        self.assertIn(0x1E60, addrs)
        non_pie = "    1000:\tmovl   $0x8049100,0x10(%esp)\n"
        self.assertIn(0x8049100, i386_referenced_addrs(non_pie))


class RiscvCrossCheckTest(unittest.TestCase):
    def test_linked_jumps_resolve_through_jal_cj_and_auipc(self):
        vectors = (
            (0x9DC, "ef020005", 5, 0xA2C),
            (0x9E8, "bda0", 0, 0xA56),
            (0x1010C, "fdbf", 0, 0x1010A),
            (0x10122, "fdaf", 0, 0x10920),
            (0x10124, "01b0", 0, 0xF924),
            (0x10112, "eff2ffff", 5, 0x10110),
            (0x10116, "eff2f77f", 5, 0x90114),
            (0x1011A, "17f3ffffe70203ff", 5, 0xF10A),
            (0x110D8, "3920", 1, 0x110E6),
        )
        for pc, blob, rd, expected in vectors:
            with self.subTest(pc=hex(pc)):
                self.assertEqual(jump_target(pc, blob, rd), expected)

    def test_zcmp_and_zcmt_encodings_match_the_isa(self):
        self.assertEqual(zcmp_pair_insn("push", 5, 0), 0xB852)
        self.assertEqual(zcmp_pair_insn("popret", 5, 0), 0xBE52)
        self.assertEqual(zcmp_pair_insn("push", 15, 0), 0xB8F2)
        self.assertEqual(zcmp_pair_insn("pop", 15, 0), 0xBAF2)
        self.assertEqual(zcmp_pair_insn("popretz", 15, 0), 0xBCF2)
        self.assertEqual(zcmp_pair_insn("popretz", 15, 2), 0xBCFA)
        self.assertEqual(zcmt_insn(32), 0xA082)
        self.assertEqual(riscv_cj_offset(0x2039), 0xE)

    def test_unrelaxed_operands_must_match_the_link_and_address_registers(self):
        self.assertIsNone(jump_target(0x10112, "eff2ffff", 6))
        self.assertIsNone(jump_target(0x1011A, "17f3ffffe70203ff", 0))
        # auipc t1 paired with jalr t0, 0x5e(t0): the address register disagrees.
        self.assertIsNone(jump_target(0xA3C, "17030000e782e205", 5))

    def test_compiler_sequences_target_save_1_and_restore_1(self):
        for name, sequence in (
            ("relaxed", RELAXED),
            ("gcc-unrelaxed", GCC_UNRELAXED),
            ("clang-unrelaxed", CLANG_UNRELAXED),
        ):
            with self.subTest(name=name):
                start, code, save, restore = sequence
                check_riscv_helpers("edge-riscv64", code, helper_symbols(start, code, save, restore))

    def test_a_four_byte_tail_jump_is_accepted_with_x0(self):
        start, code, save, _restore = RELAXED
        # The relaxed jal t0 encoding, with rd cleared, is jal x0 and the same offset.
        word = int.from_bytes(code[:4], "little")
        jal_x0 = (word & ~0xF80).to_bytes(4, "little")
        tail_pc = start + len(code) - 2
        patched = code[:-2] + jal_x0
        restore = tail_pc + (save - start)
        check_riscv_helpers("edge-riscv64", patched, helper_symbols(start, patched, save, restore))

    def test_helpers_reject_the_wrong_target_register_or_symbol(self):
        start, code, save, restore = RELAXED
        symbols = helper_symbols(start, code, save, restore)
        wrong_target = dict(symbols)
        wrong_target["__riscv_save_1"] = (save + 8, save + 16)
        missing = dict(symbols)
        del missing["__riscv_restore_1"]
        # Bit 7 is the low bit of rd. Clearing it changes jal t0 into jal x4.
        wrong_rd = bytes([code[0] & ~0x80]) + code[1:]
        cases = (
            ("wrong target", code, wrong_target, "__riscv_save_1"),
            ("missing symbol", code, missing, "__riscv_restore_1"),
            ("wrong link register", wrong_rd, symbols, "via x5"),
        )
        for name, blob, table, message in cases:
            with self.subTest(name=name):
                with self.assertRaises(SystemExit) as caught:
                    check_riscv_helpers("edge-riscv64", blob, table)
                self.assertIn(message, str(caught.exception))

    def test_inlined_subroutines_in_functions(self):
        clean = """\
 <1><10>: Abbrev Number: 1 (DW_TAG_subprogram)
    <11>   DW_AT_name        : (indirect string, offset: 0x0): spin
 <2><20>: Abbrev Number: 2 (DW_TAG_lexical_block)
 <1><30>: Abbrev Number: 1 (DW_TAG_subprogram)
    <31>   DW_AT_name        : x86_rt_spin
"""
        self.assertEqual(inlined_subroutines_in_functions(clean, ("spin", "x86_rt_spin")), set())
        with_inline = clean + """\
 <2><40>: Abbrev Number: 3 (DW_TAG_inlined_subroutine)
 <3><41>: Abbrev Number: 4 (DW_TAG_variable)
    <42>   DW_AT_name        : ignored
 <1><50>: Abbrev Number: 5 (DW_TAG_subprogram)
    <51>   DW_AT_name        : other_fn
"""
        self.assertEqual(
            inlined_subroutines_in_functions(with_inline, ("spin", "x86_rt_spin", "other_fn")),
            {"x86_rt_spin"},
        )

    def test_zcmp_accepts_a_clang_tag_and_a_marked_raw_build(self):
        cases = (
            ("clang", CLANG_ARCH, False),
            ("raw", GCC_ARCH, True),
        )
        for name, arch, untagged in cases:
            with self.subTest(name=name):
                info = readelf_info(arch, untagged=untagged)
                with patch("check_cross.output", return_value=info):
                    check_riscv_zcmp("edge-riscv64-zcmp", ZCMP, zcmp_symbols())

    def test_zcmp_accepts_an_uncompressed_s0_clear(self):
        # addi s0, zero, 0 is four bytes, so the jal with offset 6 moves with it.
        code = bytes.fromhex("52b813040000ef00600052be")
        start = ZCMP_AT
        spin = start + 6 + 6
        info = readelf_info(CLANG_ARCH)
        with patch("check_cross.output", return_value=info):
            check_riscv_zcmp("edge-riscv64-zcmp", code, zcmp_symbols(start, spin))

    def test_zcmp_rejects_bad_metadata_and_an_uncleared_frame_pointer(self):
        good = readelf_info(CLANG_ARCH)
        cases = (
            ("c extension", readelf_info(GCC_ARCH + "_c2p0_zcmp1p0"), ZCMP, "without Zcd"),
            ("zcd", readelf_info(GCC_ARCH + "_zcd1p0_zcmp1p0"), ZCMP, "without Zcd"),
            ("missing tag", readelf_info(GCC_ARCH), ZCMP, "missing Zcmp"),
            ("no attribute", "Symbol table\n", ZCMP, "without Zcd"),
            ("live s0", good, bytes.fromhex("52b80100ef00600052be"), "li s0,0"),
            ("wrong call", good, ZCMP, "li s0,0"),
        )
        for name, info, code, message in cases:
            symbols = zcmp_symbols()
            if name == "wrong call":
                symbols = zcmp_symbols(spin=SPIN_AT + 2)
            with self.subTest(name=name):
                with patch("check_cross.output", return_value=info):
                    with self.assertRaises(SystemExit) as caught:
                        check_riscv_zcmp("edge-riscv64-zcmp", code, symbols)
                self.assertIn(message, str(caught.exception))

    def test_inlined_subroutines_in_functions(self):
        clean = """\
 <1><10>: Abbrev Number: 1 (DW_TAG_subprogram)
    <11>   DW_AT_name        : (indirect string, offset: 0x0): spin
 <2><20>: Abbrev Number: 2 (DW_TAG_lexical_block)
 <1><30>: Abbrev Number: 1 (DW_TAG_subprogram)
    <31>   DW_AT_name        : x86_rt_spin
"""
        self.assertEqual(inlined_subroutines_in_functions(clean, ("spin", "x86_rt_spin")), set())
        with_inline = clean + """\
 <2><40>: Abbrev Number: 3 (DW_TAG_inlined_subroutine)
 <3><41>: Abbrev Number: 4 (DW_TAG_variable)
    <42>   DW_AT_name        : ignored
 <1><50>: Abbrev Number: 5 (DW_TAG_subprogram)
    <51>   DW_AT_name        : other_fn
"""
        self.assertEqual(
            inlined_subroutines_in_functions(with_inline, ("spin", "x86_rt_spin", "other_fn")),
            {"x86_rt_spin"},
        )


if __name__ == "__main__":
    unittest.main()
