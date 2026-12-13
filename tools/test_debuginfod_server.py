# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Unit tests for tools/debuginfod_server.py."""

import http.server
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import debuginfod_server as srv


class DebuginfodServerTests(unittest.TestCase):
    def test_index_directories_separates_shared_build_id_pair(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            exe = root / "prog"
            dbg = root / "prog.debug"
            txt = root / "notes.txt"
            exe.write_bytes(b"ELF-EXE")
            dbg.write_bytes(b"ELF-DBG")
            txt.write_bytes(b"not-elf")

            meta = {
                exe: ("abcdef0123", {"executable"}),
                dbg: ("abcdef0123", {"debuginfo"}),
                txt: None,
            }
            with mock.patch.object(srv, "read_elf_meta", side_effect=lambda p: meta[p]):
                idx = srv.index_directories([root])
            self.assertEqual(
                idx,
                {
                    ("abcdef0123", "executable"): exe,
                    ("abcdef0123", "debuginfo"): dbg,
                },
            )

    def test_http_serves_distinct_debuginfo_and_executable_and_404s_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            exe_payload = b"\x7fELFfake-executable"
            dbg_payload = b"\x7fELFfake-debuginfo"
            exe = Path(td) / "prog"
            dbg = Path(td) / "prog.debug"
            exe.write_bytes(exe_payload)
            dbg.write_bytes(dbg_payload)
            httpd = http.server.ThreadingHTTPServer(
                ("127.0.0.1", 0),
                srv.make_handler(
                    {
                        ("0123456789abcdef", "executable"): exe,
                        ("0123456789abcdef", "debuginfo"): dbg,
                    },
                    None,
                ),
            )
            port = httpd.server_address[1]
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/buildid/0123456789ABCDEF/debuginfo?q=1"
                ) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.read(), dbg_payload)

                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/buildid/0123456789abcdef/executable"
                ) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.read(), exe_payload)

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/buildid/ffffffff/debuginfo"
                    )
                self.assertEqual(ctx.exception.code, 404)
                ctx.exception.close()

                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/buildid/0123456789abcdef/source/foo.c"
                    )
                self.assertEqual(ctx.exception.code, 404)
                ctx.exception.close()
            finally:
                httpd.shutdown()
                httpd.server_close()
                t.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
