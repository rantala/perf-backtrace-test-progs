#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check parent caller recovery and child bounded stops at cfi_clone_shared."""

import argparse
import collections
import os
import re
import sys
from pathlib import Path

from compare import STYLES, complete, count_unparsed, fmt, perf_script

CRT_TAIL_RE = re.compile(
    r"^(?:__libc_start_call_main|__libc_start_main(?:_impl)?|libc_start_main_stage2|_start_c)"
    r"(?:@.*|\+0x[0-9a-f]+)?$"
)
LIBC_DSO_RE = re.compile(r"^(?:libc\.so(?:\.\d+)?|ld-musl-[\w-]+\.so\.1)$")
MAIN_ROOT_RE = re.compile(r"^(?:_start|start)(?:\+0x[0-9a-f]+)?$")


def valid_crt_tail_frame(frame):
    symbol, dso, _ = frame
    if CRT_TAIL_RE.fullmatch(symbol) is not None:
        return True
    # Without glibc debuginfo, local startup helpers such as
    # __libc_start_call_main appear as [unknown] inside libc.
    return symbol == "[unknown]" and LIBC_DSO_RE.fullmatch(os.path.basename(dso)) is not None


def read_expected(path):
    """Parse 'parent <pid>', 'shared <hex_pc>', and one or more 'child <pid>' lines."""
    parent_pid = None
    shared_pc = None
    child_pids = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        parts = raw.split()
        if not parts:
            continue
        if len(parts) != 2:
            raise ValueError(f"{path}: malformed line {raw!r}")
        kind, value = parts
        if kind == "parent":
            if parent_pid is not None or not value.isdigit() or int(value) <= 0:
                raise ValueError(f"{path}: invalid parent PID {value!r}")
            parent_pid = value
        elif kind == "shared":
            if shared_pc is not None:
                raise ValueError(f"{path}: duplicate shared address")
            try:
                shared_pc = int(value, 16)
            except ValueError as err:
                raise ValueError(f"{path}: invalid shared address {value!r}") from err
            if shared_pc <= 0:
                raise ValueError(f"{path}: expected positive shared address")
        elif kind == "child":
            if not value.isdigit() or int(value) <= 0:
                raise ValueError(f"{path}: invalid child PID {value!r}")
            child_pids.append(value)
        else:
            raise ValueError(f"{path}: unexpected tag {kind!r}")
    if parent_pid is None or shared_pc is None or not child_pids:
        raise ValueError(f"{path}: expected parent, shared, and at least one child line")
    all_pids = [parent_pid, *child_pids]
    if len(set(all_pids)) != len(all_pids):
        raise ValueError(f"{path}: PIDs must be distinct")
    return parent_pid, shared_pc, child_pids


def check(perf, data, expected_path):
    parent_pid, shared_pc, child_pids = read_expected(expected_path)
    child_set = set(child_pids)
    seen_losses = set()
    sampled, _ = perf_script(perf, data, keep_ip=True, seen_losses=seen_losses)
    ok = True
    if seen_losses:
        print("sample IPs: recording reported lost samples")
        ok = False
    if count := count_unparsed(sampled):
        print(f"sample IPs: {count} <unparsed> frame(s)")
        ok = False

    if not sampled:
        raise ValueError("no recorded samples at cfi_clone_shared")

    hits = collections.Counter()
    parent_keys = []
    child_keys = []
    unexpected = []
    for key in sorted(sampled):
        chain = sampled[key]
        tid = key[0]
        ip = chain[0][2] if chain else None
        if ip != shared_pc:
            unexpected.append((key, ip))
            continue
        if tid == parent_pid:
            parent_keys.append(key)
        elif tid in child_set:
            child_keys.append(key)
        else:
            unexpected.append((key, ip))
        hits[tid] += 1

    if unexpected:
        print(f"sample IPs: {len(unexpected)} unexpected hit(s), e.g. {unexpected[0]}")
        ok = False
    if hits[parent_pid] != len(child_pids):
        print(f"sample IPs: parent {parent_pid} hits: expected {len(child_pids)}, got {hits[parent_pid]}")
        ok = False
    for child_pid in child_pids:
        if hits[child_pid] != 1:
            print(f"sample IPs: child {child_pid} hits: expected 1, got {hits[child_pid]}")
            ok = False

    for style in STYLES:
        samples, _ = perf_script(
            perf, data, style, keep_ip=True, no_inline=True, seen_losses=seen_losses,
        )
        if count := count_unparsed(samples):
            print(f"{style}: {count} <unparsed> frame(s)")
            ok = False
        if samples.keys() != sampled.keys():
            missing = len(sampled.keys() - samples.keys())
            extra = len(samples.keys() - sampled.keys())
            print(f"{style}: {missing} missing and {extra} extra sample(s)")
            ok = False

        p_ok = 0
        p_example = None
        for key in parent_keys:
            chain = samples.get(key, ())
            if (
                len(chain) >= 3
                and chain[0][0] == "cfi_clone_after"
                and chain[0][2] == shared_pc
                and chain[1][0] == "clone_caller"
                and chain[2][0] == "main"
                and (
                    len(chain) == 3
                    or (
                        complete(chain)
                        and MAIN_ROOT_RE.fullmatch(chain[-1][0]) is not None
                        and all(valid_crt_tail_frame(frame) for frame in chain[3:-1])
                    )
                )
            ):
                p_ok += 1
            elif p_example is None:
                p_example = chain

        c_ok = 0
        c_example = None
        for key in child_keys:
            chain = samples.get(key, ())
            if (
                len(chain) == 1
                and chain[0][0] == "cfi_clone_after"
                and chain[0][2] == shared_pc
            ):
                c_ok += 1
            elif c_example is None:
                c_example = chain

        print(
            f"{style}: parent {p_ok}/{len(parent_keys)} matched, "
            f"child {c_ok}/{len(child_keys)} bounded stops"
        )
        if p_example is not None:
            print("  parent expected: cfi_clone_after < clone_caller < main")
            print(f"  parent observed: {' < '.join(map(fmt, p_example)) or '<empty>'}")
        if c_example is not None:
            print("  child expected:  cfi_clone_after (1 frame)")
            print(f"  child observed:  {' < '.join(map(fmt, c_example)) or '<empty>'}")
        if p_ok != len(parent_keys) or c_ok != len(child_keys):
            ok = False

    if seen_losses:
        ok = False
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("data", type=Path)
    parser.add_argument("expected", type=Path)
    args = parser.parse_args()
    try:
        return 0 if check(args.perf, args.data, args.expected) else 1
    except (OSError, ValueError, RuntimeError) as err:
        sys.exit(str(err))


if __name__ == "__main__":
    sys.exit(main())
