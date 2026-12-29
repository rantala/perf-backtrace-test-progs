# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from retag_build_id import retag_note_bytes
from sstrip import extract_symmap, main as sstrip_main


class RetagAndSymmapTest(unittest.TestCase):
    def test_retag_note_bytes_xors_last_byte_and_validates(self):
        desc = bytes(range(1, 21))
        note = (4).to_bytes(4, "little") + (20).to_bytes(4, "little") + (3).to_bytes(4, "little") + b"GNU\x00" + desc
        buf = b"\xaa" * 4 + note
        out = retag_note_bytes(buf, 4, len(note), 0x53)
        self.assertEqual(out[:-1], buf[:-1])
        self.assertEqual(out[-1], desc[-1] ^ 0x53)
        for mask in (0, 256):
            with self.assertRaises(ValueError):
                retag_note_bytes(buf, 4, len(note), mask)
        with self.assertRaises(ValueError):
            retag_note_bytes(buf, 4, 8, 1)

    def test_extract_symmap_and_sstrip_cli(self):
        notes = "    Build ID: aabbccddeeff0011223344556677889900112233\n"
        nm_out = (
            "0000000000401240 0000000000000046 T leaf\n"
            "0000000000401290 0000000000000020 T bridge\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "eh-split-phdr-sstrip"
            symmap_path = root / "syms.json"
            hdr = bytearray(b"\x7fELF\x02\x01" + b"\x00" * 64)
            hdr[16:18] = (2).to_bytes(2, "little")  # ET_EXEC
            exe.write_bytes(bytes(hdr))
            with patch("sstrip.subprocess.check_output", side_effect=[notes, nm_out]):
                symmap = extract_symmap(exe, ("leaf", "bridge"))
            self.assertEqual(
                symmap,
                {
                    "dso": "eh-split-phdr-sstrip",
                    "build_id": "aabbccddeeff0011223344556677889900112233",
                    "symbols": {"leaf": [0x401240, 0x401286], "bridge": [0x401290, 0x4012B0]},
                },
            )
            with patch("sstrip.subprocess.check_output", side_effect=[notes, nm_out]):
                with self.assertRaisesRegex(ValueError, "missing_sym"):
                    extract_symmap(exe, ("missing_sym",))

            with (
                patch("sys.argv", ["sstrip.py", "--write-symmap", str(symmap_path), "--symbols", "leaf", str(exe)]),
                patch("sstrip.extract_symmap", return_value=symmap),
                patch("sstrip.sstrip_bytes", return_value=b"stripped"),
            ):
                sstrip_main()
            self.assertEqual(exe.read_bytes(), b"stripped")
            self.assertEqual(json.loads(symmap_path.read_text(encoding="utf-8")), symmap)


if __name__ == "__main__":
    unittest.main()
