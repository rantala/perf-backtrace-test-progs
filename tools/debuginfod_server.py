#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Minimal local debuginfod HTTP server for test harnesses.

Indexes ELF files in the given directories by GNU Build ID and artifact kind
(split debuginfo vs executable) and serves /buildid/<hex>/debuginfo and
/buildid/<hex>/executable over loopback HTTP.
"""

import argparse
import http.server
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

BUILD_ID_RE = re.compile(r"Build ID:\s*([0-9a-fA-F]+)")
ROUTE_RE = re.compile(r"^/buildid/([0-9a-fA-F]+)/(debuginfo|executable)$")
SECTION_RE = re.compile(r"^\s*\[\s*\d+\]\s+(\S+)\s+(\S+)\b", re.M)


def read_elf_meta(path: Path) -> tuple[str, set[str]] | None:
    """Return (build_id, kinds) where kinds is a subset of {'debuginfo', 'executable'}."""
    try:
        out = subprocess.check_output(
            ["readelf", "-nWS", str(path)],
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    m = BUILD_ID_RE.search(out)
    if not m:
        return None
    sections = dict(SECTION_RE.findall(out))
    has_text = sections.get(".text") == "PROGBITS"
    has_debug = any(
        sections.get(sec) == "PROGBITS"
        for sec in (".debug_info", ".debug_frame", ".debug_line")
    )
    kinds: set[str] = set()
    if has_debug:
        kinds.add("debuginfo")
    if has_text:
        kinds.add("executable")
    if not kinds:
        kinds.add("debuginfo")
    return m.group(1).lower(), kinds


def index_directories(dirs: list[Path]) -> dict[tuple[str, str], Path]:
    index: dict[tuple[str, str], Path] = {}
    entries: list[Path] = []
    for root in dirs:
        if root.is_file():
            entries.append(root)
        elif root.is_dir():
            entries.extend(p for p in sorted(root.rglob("*")) if p.is_file())
    for entry in entries:
        meta = read_elf_meta(entry)
        if not meta:
            continue
        bid, kinds = meta
        # Prefer dedicated split debuginfo / stripped executable over combined files.
        is_dedicated = len(kinds) == 1
        for kind in kinds:
            if is_dedicated or (bid, kind) not in index:
                index[(bid, kind)] = entry
    return index


def make_handler(index: dict[tuple[str, str], Path], log_stream):
    log_lock = threading.Lock()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            m = ROUTE_RE.match(path)
            if not m:
                self.send_error(404)
                return
            bid = m.group(1).lower()
            kind = m.group(2)
            target = index.get((bid, kind))
            if target is None or not target.is_file():
                self.send_error(404)
                return
            try:
                with target.open("rb") as fp:
                    size = os.fstat(fp.fileno()).st_size
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Length", str(size))
                    self.end_headers()
                    shutil.copyfileobj(fp, self.wfile)
            except OSError:
                self.send_error(404)

        def log_message(self, fmt, *args):
            if log_stream is not None:
                with log_lock:
                    log_stream.write(f"{self.address_string()} - {fmt % args}\n")
                    log_stream.flush()

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--port-file", type=Path, help="write bound TCP port to PATH")
    ap.add_argument("--log-file", type=Path, help="write HTTP request logs to PATH")
    ap.add_argument("dirs", nargs="+", type=Path, help="directories or files to index")
    args = ap.parse_args()

    index = index_directories(args.dirs)
    log_stream = args.log_file.open("a", encoding="utf-8") if args.log_file else sys.stderr
    httpd = http.server.ThreadingHTTPServer((args.host, args.port), make_handler(index, log_stream))
    bound_port = httpd.server_address[1]
    if args.port_file:
        tmp = args.port_file.with_suffix(args.port_file.suffix + ".tmp")
        tmp.write_text(f"{bound_port}\n", encoding="utf-8")
        tmp.replace(args.port_file)
    else:
        print(bound_port, flush=True)

    def _stop(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        httpd.serve_forever()
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        httpd.server_close()
        if args.log_file:
            log_stream.close()


if __name__ == "__main__":
    main()
