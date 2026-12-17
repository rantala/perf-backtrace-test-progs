import os
import re
import subprocess
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from compare import FRAME_DSO


def parse(text):
    samples = {}
    seen = Counter()
    header = re.compile(r"^\s*(\d+)\s+([0-9.]+):\s*(.*)")
    frame = re.compile(rf"^\s*([0-9a-f]+) (.+) \(({FRAME_DSO})\)$")
    for line in text.splitlines():
        match = header.match(line)
        if match:
            tid, time, line = match.groups()
            ns = int(Decimal(time) * 10**9)
            key = int(tid), ns, seen[tid, ns]
            seen[tid, ns] += 1
            samples[key] = []
        match = frame.match(line)
        if match:
            addr, symbol, dso = match.groups()
            samples[key].append((int(addr, 16), symbol, Path(dso)))
    return samples


def check(name, perf=None):
    def report(suffix, option):
        if perf:
            # Symbolize like tools/compare.py: no debuginfod, no user perfconfig.
            env = dict(os.environ, DEBUGINFOD_URLS="", PERF_CONFIG=os.devnull)
            return parse(subprocess.check_output(
                [perf, "script", "--ns", "-i", name + ".data", "-F",
                 "tid,time,ip,sym,dso", option], text=True, env=env))
        return parse(Path(name + suffix).read_text())

    phases = {}
    mappings = {}
    complete = True
    for line in Path(name + ".phases").read_text().splitlines():
        fields = line.split()
        if fields[0] == "map":
            _, letter, ns, base, lo, hi, path = line.split(maxsplit=6)
            mappings[letter] = int(lo, 16), int(hi, 16), Path(path).resolve()
            continue
        phase, pid, tid, begin, end, lo, hi, result = fields
        phases[phase] = int(tid), int(begin), int(end), int(lo, 16), int(hi, 16)
    if not phases:
        raise ValueError(f"{name}: no workload phases")
    if mappings and (set(mappings) != {"a", "b"} or set(phases) != {"aaaa", "abab", "baba", "bbbb"}):
        raise ValueError(f"{name}: incomplete namespace workload")
    raw = report(".sample", "--hide-call-graph")
    chains = {
        style: report("." + style, "--unwind-style=" + style)
        for style in ["libdw", "libunwind"]
    }
    callers = {
        "before-main": ("phase_a_leaf", "before_main_caller"),
        "before-worker": ("phase_a_leaf", "before_worker_caller"),
        "after-main": ("phase_b_leaf", "after_main_caller"),
    }
    for phase, (tid, begin, end, lo, hi) in phases.items():
        hits = [key for key, chain in raw.items()
                if key[0] == tid and begin <= key[1] <= end
                and chain and lo <= chain[0][0] < hi]
        if not hits:
            raise ValueError(f"{name}: {phase}: no qualifying sampled IPs")
        for style, samples in chains.items():
            good = empty = 0
            for key in hits:
                frames = samples.get(key, [])
                if not frames:
                    empty += 1
                    continue
                if mappings:
                    if (len(frames) < 7 or frames[0][1] != "namespace_leaf"
                            or [f[1] for f in frames[5:7]] != ["measure", "main"]):
                        continue
                    expected = list(reversed(phase))
                    good += all(mappings[letter][0] <= addr < mappings[letter][1]
                                and fn == "ns_hop" and dso == mappings[letter][2]
                                for letter, (addr, fn, dso) in zip(expected, frames[1:5]))
                else:
                    leaf, caller = callers[phase]
                    side = "before" if phase.startswith("before") else "after"
                    if name.startswith("contiguous") or name == "isolated-normal":
                        side = "contiguous-" + side
                    path = (Path(side) / "image").resolve()
                    good += (raw[key][0][1:] == (leaf, path)
                             and [(frame[1], frame[2]) for frame in frames[:2]] == [
                                 (leaf, path), (caller, path)])
            print(f"{name} {phase} {style} {good}/{len(hits)} matched, {empty} empty")
            complete &= good == len(hits)
    return complete


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Check raw IPs, phase intervals and caller chains.")
    parser.add_argument("--strict", action="store_true", help="exit nonzero on any missed chain")
    parser.add_argument("--perf", help="read the recording directly with this perf binary")
    parser.add_argument("names", nargs="+", help="recording prefixes in the current directory")
    args = parser.parse_args()
    complete = all([check(name, args.perf) for name in args.names])
    sys.exit(1 if args.strict and not complete else 0)
