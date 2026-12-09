"""Count expected prefixes for samples selected from the recorded instruction pointer."""
import argparse
from collections import Counter
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["REPO"]) / "tools"))
from compare import STYLES, perf_script

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--perf", default=os.environ.get("PERF", "perf"))
parser.add_argument("--chain", required=True, help="comma-separated names, innermost first")
parser.add_argument("files", nargs="+")
args = parser.parse_args()
expected = tuple(args.chain.split(","))
for name in args.files:
    raw, _ = perf_script(args.perf, name)
    sample_ids = [key for key, frames in raw.items() if frames and frames[0][0] == expected[0]]
    if not sample_ids:
        raise SystemExit(f"{name}: no raw samples in {expected[0]}")
    for style in STYLES:
        samples, _ = perf_script(args.perf, name, style)
        counts = Counter(
            tuple(symbol for symbol, *_ in samples.get(key, ())[:len(expected)])
            for key in sample_ids
        )
        print(name, style, f"{counts[expected]}/{len(sample_ids)}", counts.most_common(2))
