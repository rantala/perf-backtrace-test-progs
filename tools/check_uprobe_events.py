#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Verify recorded probe event counts and symbols in a uprobe perf.data file."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

from compare import FRAME_RE

EVENT_LINE_RE = re.compile(r"^\s*(\S+):(?:\s+(.*))?$")


def parse_event_script(text):
    """Parse `perf script --hide-call-graph -F event,ip,sym,dso` output."""
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        match = EVENT_LINE_RE.match(line)
        if not match:
            raise ValueError(f"unrecognized perf script line: {line!r}")
        event_name = match.group(1)
        rest = match.group(2) or ""
        frame = None
        if rest:
            frame_match = FRAME_RE.match(" " + rest)
            if frame_match:
                frame = (int(frame_match.group(1), 16), frame_match.group(2), frame_match.group(3))
        rows.append((event_name, frame, rest))
    return rows


def event_matches(actual, expected):
    """Return True if actual matches expected or carries perf event modifiers."""
    return actual == expected or actual.startswith(expected + "/")


def check_events(data, event, expected, text, *, symbol=None, exact_total=False):
    """Validate event count, optional symbol, and optional exact total sample count."""
    rows = parse_event_script(text)
    total = len(rows)
    matched = 0
    wrong_symbol = 0
    example = None
    for actual_event, frame, rest in rows:
        if not event_matches(actual_event, event):
            continue
        matched += 1
        if symbol is not None:
            actual_sym = frame[1] if frame is not None else None
            if actual_sym != symbol:
                wrong_symbol += 1
                if example is None:
                    example = f"{actual_event}: {rest or '<empty>'}"

    extra_info = f", wrong symbol {wrong_symbol}" if symbol is not None else ""
    print(f"{data}: {event} {matched}/{expected} events (total {total}{extra_info})")
    if example is not None:
        print(f"  expected symbol {symbol}, observed {example}")
    if exact_total and total != expected:
        print(f"  expected exactly {expected} total events, got {total}")
    return (
        matched == expected
        and (symbol is None or wrong_symbol == 0)
        and (not exact_total or total == expected)
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("--event", required=True, help="expected probe event name")
    parser.add_argument("--expected", required=True, type=int, help="expected matching event count")
    parser.add_argument("--symbol", help="require every matching event to resolve to this symbol")
    parser.add_argument(
        "--exact-total",
        action="store_true",
        help="require total event count to equal --expected",
    )
    parser.add_argument("data", type=Path, help="perf.data recording")
    args = parser.parse_args(argv)
    if args.expected <= 0:
        parser.error("--expected must be positive")

    cmd = [
        args.perf, "script", "--hide-call-graph", "-i", str(args.data), "-F", "event,ip,sym,dso",
    ]
    env = dict(os.environ, LC_ALL="C", PERF_CONFIG=os.devnull, DEBUGINFOD_URLS="")
    try:
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    except OSError as err:
        sys.exit(str(err))
    if res.returncode:
        print(f"{args.data}: perf script failed:\n{res.stderr[-2000:]}", file=sys.stderr)
        return 1
    losses = [line.strip() for line in res.stderr.splitlines() if re.search(r"\blost\b", line, re.I)]
    if losses:
        for line in losses:
            print(f"{args.data}: {line}", file=sys.stderr)
        return 1
    try:
        ok = check_events(
            args.data,
            args.event,
            args.expected,
            res.stdout,
            symbol=args.symbol,
            exact_total=args.exact_total,
        )
    except ValueError as err:
        print(f"{args.data}: {err}", file=sys.stderr)
        return 1
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
