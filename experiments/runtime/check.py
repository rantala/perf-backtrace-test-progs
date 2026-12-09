import collections
import os
from pathlib import Path
import subprocess
import sys

repo = Path(os.environ["REPO"])
sys.dont_write_bytecode = True
sys.path.insert(0, str(repo / "tools"))
from compare import parse

root = Path(__file__).resolve().parent
perf = os.environ.get("PERF", "perf")
prefix = {
    "safestack": ["split_spin", "split_large", "split_outer", "main"],
    "regular": ["split_spin", "split_large", "split_outer", "main"],
}

for abi in ("sysv", "ms"):
    for path in ("direct", "call", "closure", "both"):
        call = path in ("call", "both")
        closure = path in ("closure", "both")
        wanted = ["ffi_spin", "ffi_handler" if closure else abi + "_plain"]
        if closure:
            wanted.append("libffi")
        wanted.append(abi + "_host")
        if call:
            wanted.append("libffi")
        wanted.extend(["matrix_outer", "main"])
        prefix[abi + "-" + path] = wanted
prefix["ms-both-fp"] = prefix["ms-both"]

def report(case, mode):
    args = [perf, "script", "--ns", "-i", str(root / (case + ".data")),
            "-F", "tid,time,ip,sym,dso"]
    if os.environ.get("CHECK_SYMFS"):
        args += ["--symfs", os.environ["CHECK_SYMFS"]]
    args += ["--hide-call-graph"] if mode == "ip" else ["--unwind-style=" + mode]
    run = subprocess.run(args, text=True, capture_output=True, check=True,
                         env={**os.environ, "DEBUGINFOD_URLS": ""})
    return parse(run.stdout)

def names(frames):
    values = ["libffi" if Path(dso).name.startswith("libffi.so") else sym
              for sym, dso, _ in frames]
    return [value for i, value in enumerate(values)
            if value != "libffi" or i == 0 or values[i - 1] != "libffi"]

for case in sys.argv[1:] or prefix:
    want = prefix[case]
    reference = report(case, "ip")
    hot = [key for key, chain in reference.items() if chain and chain[0][0] == want[0]]
    print(f"{case}: qualifying {len(hot)} of {len(reference)} total samples")
    if not hot:
        raise SystemExit("no qualifying samples")
    previous = None
    for mode in ("libdw", "libunwind"):
        maps = report(case, mode)
        wanted = sum(names(maps.get(k, []))[:len(want)] == want for k in hot)
        short = sum(names(maps.get(k, [])) == want[:2] for k in hot)
        outer = sum("main" in names(maps.get(k, [])) for k in hot)
        missing = sum(not maps.get(k) for k in hot)
        print(f"  {mode} expected ordered prefix {wanted}/{len(hot)}, reached main {outer}, "
              f"ended at second frame {short}, empty/missing {missing}")
        examples = collections.Counter(tuple((symbol, Path(dso).name) for symbol, dso, _ in maps.get(k, [])) for k in hot)
        for ex, count in examples.most_common(2):
            print(f"    {count}x " + " < ".join(f"{n}[{d}]" for n,d in ex))
        if previous is not None:
            diffs = sum(maps.get(k) != previous.get(k) for k in hot)
            print(f"  differing backend chains {diffs}/{len(hot)}")
        previous = maps
