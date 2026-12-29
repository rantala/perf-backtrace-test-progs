#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check DWARF callers against the calls in each sample's branch stack.

Record a user space branch stack of calls and returns, for example with
perf record -j any_call,any_ret,u,save_type --call-graph dwarf. Walking
the branch stack from the newest entry, each return cancels the next
older call. The remaining calls had not returned when the sample was
taken. The newest such call must enter the sampled function. Each older
one must enter the function that contains the next newer call site. The
reference chain ends at the first call that breaks this, for example at
a tail call or a signal handler, which is entered without a call.

The newest call may also enter another function, unless the sampled
function itself made that call. That function either tail-called the
sampled one, or its call to the sampled function is missing from the
branch stack. The reference then starts at caller 1 or caller 2, and a
chain that agrees from caller 2 is counted separately.

Caller frame N of a DWARF chain must lie inside the Nth reference call
instruction, because perf reports callers at the return address minus
one. Without save_type branch types, every entry is treated as a call,
as in the call stack mode of Intel LBR (-j stack,u).
"""

import argparse
import collections
import os
import re
import subprocess
import sys

from compare import HEAD_RE, STYLES, fmt, perf_script, warn_lost

FLAGS = r"/[A-Z-]*/[X-]/[A-]/\d+/([A-Z_-]*)/[A-Z_-]+(?: |$)"
ADDRESS_RE = re.compile(r"0x([0-9a-f]+)/0x([0-9a-f]+)" + FLAGS)
SYMBOL = r"(\[unknown\]|.+?\+0x[0-9a-f]+)"
SYMBOL_RE = re.compile(SYMBOL + "/" + SYMBOL + FLAGS)
OFFSET_RE = re.compile(r"\+0x[0-9a-f]+$")
CALLS = {"", "-", "CALL", "IND_CALL"}
# x86-64 instructions are at most 15 bytes long.
MAX_CALL_LENGTH = 15

Call = collections.namedtuple("Call", "site site_function target_function")


def function(symbol):
    return OFFSET_RE.sub("", symbol).removesuffix("@plt")


def script_lines(perf, data, field, *, seen_losses=None):
    cmd = [perf, "script", "--ns", "-i", data, "-F", f"tid,time,{field}"]
    # Symbolize like compare.perf_script, so branch and leaf names agree.
    env = dict(os.environ, DEBUGINFOD_URLS="", PERF_CONFIG=os.devnull)
    out = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if out.returncode:
        raise RuntimeError(f"perf script ({field}) failed:\n{out.stderr[-2000:]}")
    warn_lost(data, out.stderr, seen_losses)
    occurrences = collections.Counter()
    for line in out.stdout.splitlines():
        m = HEAD_RE.match(line)
        if m:
            key = m.groups()
            yield (*key, occurrences[key]), line[m.end() :]
            occurrences[key] += 1


def branch_stacks(perf, data, *, seen_losses=None):
    """Return each sample's branch entries, newest first, and the samples
    whose address and symbol entries could not be paired, as (key, brstack
    text, brstacksym text) with None for a sample missing from one output."""
    kwargs = {"seen_losses": seen_losses} if seen_losses is not None else {}
    addresses = dict(script_lines(perf, data, "brstack", **kwargs))
    names = dict(script_lines(perf, data, "brstacksym", **kwargs))
    stacks = {}
    unpaired = []
    for key in sorted(addresses.keys() | names.keys()):
        entries = ADDRESS_RE.findall(addresses.get(key, ""))
        symbols = SYMBOL_RE.findall(names.get(key, "").lstrip())
        if key not in addresses or key not in names or len(symbols) != len(entries):
            unpaired.append((key, addresses.get(key), names.get(key)))
            continue
        stacks[key] = [
            (kind, Call(int(site, 16), function(source), function(target)))
            for (site, _, kind), (source, target, _) in zip(entries, symbols)
        ]
    return stacks, unpaired


def reference(leaf, entries):
    """Return the call sites of the callers of leaf, innermost first, and
    whether the newest call enters a function other than leaf."""
    pending = 0
    sites = []
    callee = leaf
    indirect = False
    for kind, call in entries:
        if kind == "RET":
            pending += 1
        elif kind in CALLS:
            if pending:
                pending -= 1
                continue
            if call.target_function != callee:
                if sites or call.site_function == leaf:
                    break
                indirect = True
            sites.append(call.site)
            callee = call.site_function
    return sites, indirect


def align(frames, sites, first):
    """Return (result, verified callers, depth of the first problem)."""
    for depth, site in enumerate(sites, first):
        if depth >= len(frames):
            return "stopped", depth - first, depth
        if not site <= frames[depth][2] < site + MAX_CALL_LENGTH:
            return "mismatch", depth - first, depth
    return "agree", len(sites), None


def check(chain, sites, indirect):
    frames = [frame for frame in chain if frame[1] != "inlined"]
    result = align(frames, sites, 1)
    if indirect and result[0] != "agree":
        shifted = align(frames, sites, 2)
        if shifted[0] == "agree":
            return "shifted", *shifted[1:]
    return result


def report(name, perf, data, examples):
    seen_losses = set()
    stacks, unpaired = branch_stacks(perf, data, seen_losses=seen_losses)
    sampled, _ = perf_script(perf, data, seen_losses=seen_losses)
    if unpaired:
        # These samples have no reference, so the check fails. The paired
        # samples are still reported below.
        print(
            f"{name}: {len(unpaired)}/{len(sampled)} sample(s) with unpaired "
            "branch stack addresses and symbols",
            file=sys.stderr,
        )
        for (tid, timestamp, _), entries, symbols in unpaired[:examples]:
            print(f"  TID {tid} at {timestamp}:", file=sys.stderr)
            for field, text in (("brstack", entries), ("brstacksym", symbols)):
                shown = "<no line>" if text is None else text.strip()[:300] or "<empty>"
                print(f"    {field}: {shown}", file=sys.stderr)
    references = {}
    for key, entries in stacks.items():
        leaf = sampled.get(key)
        if leaf and (found := reference(function(leaf[0][0]), entries))[0]:
            references[key] = found
    if not references:
        print(f"{name}: no samples with a reference chain in their branch stack")
        return False
    depth = sum(len(sites) for sites, _ in references.values()) / len(references)
    print(
        f"{name}: {len(references)}/{len(sampled)} sample(s) with a reference chain, "
        f"{depth:.1f} caller(s) on average"
    )
    for style in STYLES:
        samples, _ = perf_script(perf, data, style, keep_ip=True, seen_losses=seen_losses)
        results = collections.Counter()
        verified = total = 0
        mismatches = []
        for key, (sites, indirect) in references.items():
            chain = samples.get(key, [])
            result, good, problem = check(chain, sites, indirect)
            results[result] += 1
            verified += good
            total += len(sites)
            if result == "mismatch":
                mismatches.append((problem, sites[problem - 1], chain))
        print(
            f"  {style}: agree {results['agree']}, from caller 2 {results['shifted']}, "
            f"mismatch {results['mismatch']}, stopped {results['stopped']}; "
            f"callers {verified}/{total}"
        )
        for problem, site, chain in mismatches[:examples]:
            print(f"    frame {problem} is not the call at {site:#x}:")
            print(f"      {' < '.join(map(fmt, chain))}")
    if seen_losses:
        print(f"{name}: perf reported lost samples or chunks during replay", file=sys.stderr)
    return not unpaired and not seen_losses


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--perf", default="perf")
    ap.add_argument(
        "--examples", type=int, default=1, help="mismatching chains to show"
    )
    ap.add_argument("data", nargs="+", help="perf.data files with branch stacks")
    args = ap.parse_args()
    ok = True
    for data in args.data:
        name = data.rsplit("/", 1)[-1].removesuffix(".data")
        try:
            ok = report(name, args.perf, data, args.examples) and ok
        except RuntimeError as err:
            print(f"{name}: {err}", file=sys.stderr)
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
