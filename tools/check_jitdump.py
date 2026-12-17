# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Require real JIT_CODE_LOAD records for the three runtime workload methods."""

import argparse
import sys
from pathlib import Path
from struct import Struct

from compare import JIT_CHAINS


def check_dump(runtime, data):
    pattern, expected = JIT_CHAINS[runtime]
    order = {b"DTiJ": "<", b"JiTD": ">"}.get(data[:4])
    if not order or len(data) < 40:
        raise ValueError("invalid jitdump header")
    header = Struct(order + "6I2Q")
    _, version, offset, _, _, _, _, flags = header.unpack_from(data)
    if version > 1:
        raise ValueError(f"unsupported jitdump version {version}")
    # perf reserves all flag bits except JITDUMP_FLAGS_ARCH_TIMESTAMP.
    if flags & ~1:
        raise ValueError(f"unsupported jitdump flags {flags:#x}")
    if not header.size <= offset <= len(data):
        raise ValueError("invalid jitdump header size")

    prefix = Struct(order + "IIQ")
    load = Struct(order + "IIQIIQQQQ")
    found = set()
    while offset < len(data):
        if len(data) - offset < prefix.size:
            raise ValueError("truncated jitdump record header")
        kind, size, _ = prefix.unpack_from(data, offset)
        end = offset + size
        if size < prefix.size or end > len(data):
            raise ValueError(f"invalid jitdump record size at {offset}")
        if kind == 0:  # JIT_CODE_LOAD
            start = offset + load.size
            nul = data.find(b"\0", start, end)
            if nul < 0:
                raise ValueError(f"missing jitdump symbol at {offset}")
            match = pattern.match(data[start:nul].decode(errors="replace"))
            if match:
                # .NET also emits unrelated stub ranges without code bytes.
                code_size = load.unpack_from(data, offset)[-2]
                if not 0 < code_size <= end - nul - 1:
                    raise ValueError(f"missing code bytes for {match[1]}")
                found.add(match[1])
        offset = end
    missing = set(expected) - found
    if missing:
        raise ValueError(f"missing JIT methods: {', '.join(sorted(missing))}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", choices=JIT_CHAINS)
    parser.add_argument("dump", type=Path)
    args = parser.parse_args()
    try:
        check_dump(args.runtime, args.dump.read_bytes())
    except (OSError, ValueError) as err:
        sys.exit(f"{args.dump}: {err}")
