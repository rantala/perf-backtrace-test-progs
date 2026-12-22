# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from patch_pcrel_sleb import (
    DW_EH_PE_PCREL_SDATA4,
    DW_EH_PE_PCREL_SLEB128,
    cie_fde_enc_offset,
    decode_leb128,
    encode_sleb128,
    patch_binary,
    patch_eh_frame_bytes,
    retag_build_id,
)


def make_cie(extra=b""):
    body = b"\x00\x00\x00\x00\x01zR\x00\x01\x78\x10\x01" + bytes([DW_EH_PE_PCREL_SDATA4]) + b"\x0c\x07\x08\x90\x01" + extra
    return struct.pack("<I", len(body)) + body


def make_fde(cie_pos, fde_pos, eh_va, target_va, target_size, cfa=b"\x00\x0e\x30"):
    cie_ptr = (fde_pos + 4) - cie_pos
    loc_off = fde_pos + 8
    rel = target_va - (eh_va + loc_off)
    body = struct.pack("<IiI", cie_ptr, rel, target_size) + cfa
    return struct.pack("<I", len(body)) + body


class PatchPcrelSlebTest(unittest.TestCase):
    def test_sleb128_roundtrip(self):
        for value in (0, 1, 14, 63, 64, -1, -64, -65, -128, -3816):
            with self.subTest(value=value):
                enc = encode_sleb128(value)
                dec, end = decode_leb128(enc, 0, signed=True)
                self.assertEqual((dec, end), (value, len(enc)))

    def test_patches_dedicated_cie_and_preserves_length(self):
        eh_va = 0x2000
        target_va = 0x1100
        target_size = 14
        cfa = b"\x00\x44\x0e\x30\x49\x0e\x08"
        cie = make_cie()
        fde = make_fde(0, len(cie), eh_va, target_va, target_size, cfa=cfa)
        eh = cie + fde + b"\x00\x00\x00\x00"

        patched = patch_eh_frame_bytes(eh, eh_va, target_va, target_size)
        self.assertEqual(len(patched), len(eh))
        enc_off = cie_fde_enc_offset(patched, 0)
        self.assertEqual(patched[enc_off], DW_EH_PE_PCREL_SLEB128)

        loc_off = len(cie) + 8
        delta, pos = decode_leb128(patched, loc_off, signed=True)
        size, pos = decode_leb128(patched, pos, signed=True)
        self.assertLess(delta, 0)
        self.assertEqual(eh_va + loc_off + delta, target_va)
        self.assertEqual(size, target_size)
        self.assertTrue(patched[pos : pos + len(cfa)] == cfa)
        self.assertEqual(patched[pos + len(cfa) : len(cie) + len(fde)], b"\x00" * (loc_off + 8 - pos))

    def test_rejects_shared_cie_non_negative_delta_and_missing_fde(self):
        eh_va = 0x2000
        cie = make_cie()
        fde1 = make_fde(0, len(cie), eh_va, 0x1100, 14)
        fde2 = make_fde(0, len(cie) + len(fde1), eh_va, 0x1120, 14)
        shared = cie + fde1 + fde2 + b"\x00\x00\x00\x00"
        with self.assertRaisesRegex(ValueError, "shared"):
            patch_eh_frame_bytes(shared, eh_va, 0x1100, 14)

        fwd_eh = cie + make_fde(0, len(cie), eh_va, 0x3000, 14) + b"\x00\x00\x00\x00"
        with self.assertRaisesRegex(ValueError, "negative"):
            patch_eh_frame_bytes(fwd_eh, eh_va, 0x3000, 14)

        with self.assertRaisesRegex(ValueError, "expected 1"):
            patch_eh_frame_bytes(fwd_eh, eh_va, 0x1999, 14)

    def test_cie_fde_enc_offset_bounds_unterminated_augmentation(self):
        # Version 1 CIE whose augmentation string has no NUL terminator within length.
        body = b"\x00\x00\x00\x00\x01zR"
        eh = struct.pack("<I", len(body)) + body + b"\x00zR\x00\x01\x78\x10\x01\x1b"
        self.assertIsNone(cie_fde_enc_offset(eh, 0))

    def test_retag_build_id_and_patch_binary(self):
        bid = bytes(range(20))
        note = struct.pack("<III", 4, len(bid), 3) + b"GNU\x00" + bid
        retagged = retag_build_id(note, 0, len(note))
        self.assertEqual(retagged[:-1], note[:-1])
        self.assertEqual(retagged[-1], note[-1] ^ DW_EH_PE_PCREL_SLEB128)
        with self.assertRaisesRegex(ValueError, "malformed"):
            retag_build_id(struct.pack("<III", 4, len(bid), 2) + b"GNU\x00" + bid, 0, len(note))

        eh_va = 0x2000
        cie = make_cie()
        fde = make_fde(0, len(cie), eh_va, 0x1100, 14)
        eh = cie + fde + b"\x00\x00\x00\x00"
        blob = eh + note
        secs = (
            f"  [ 1] .eh_frame PROGBITS {eh_va:016x} {0:06x} {len(eh):06x}\n"
            f"  [ 2] .note.gnu.build-id NOTE {0x3000:016x} {len(eh):06x} {len(note):06x}\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "prog"
            binary.write_bytes(blob)
            with (
                patch("patch_pcrel_sleb.subprocess.check_output", return_value=secs),
                patch("patch_pcrel_sleb.find_symbol", return_value=(0x1100, 14)),
            ):
                patch_binary(binary, "pcrel_sleb_frame")
            after = binary.read_bytes()
            self.assertEqual(after[cie_fde_enc_offset(after[: len(eh)], 0)], DW_EH_PE_PCREL_SLEB128)
            self.assertEqual(after[-1], bid[-1] ^ DW_EH_PE_PCREL_SLEB128)


if __name__ == "__main__":
    unittest.main()
