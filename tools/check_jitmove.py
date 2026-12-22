# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Check symbolization and caller recovery after a JIT code move or address reuse."""

import argparse
import os
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

from compare import STYLES, count_unparsed, perf_script


def tool_env():
    return dict(os.environ, LC_ALL="C", DEBUGINFOD_URLS="")


def read_ranges(path, reuse):
    rows = []
    for line in path.read_text().splitlines():
        parts = line.split()
        if parts and parts[0] == "pid" and len(parts) == 2 and parts[1].isdigit():
            continue
        phase, start, end, *times = parts
        if len(times) != int(reuse):
            raise ValueError("expected a load timestamp only with --reuse")
        rows.append((phase, int(start, 16), int(end, 16), int(times[0]) if reuse else 0))
    if [row[0] for row in rows] != ["before", "after"]:
        raise ValueError("expected before and after ranges")
    _, first, first_end, first_ns = rows[0]
    _, second, second_end, second_ns = rows[1]
    if not (first < first_end and second < second_end):
        raise ValueError("expected nonempty ranges")
    if reuse:
        if first != second or first_end != second_end or not 0 < first_ns < second_ns:
            raise ValueError("expected identical code ranges and increasing load times")
    elif first < second_end and second < first_end:
        raise ValueError("the two code ranges overlap")
    return rows


def phase_hits(sampled, start, end, load_ns, next_ns):
    hits = {}
    for key, frames in sampled.items():
        if not frames or not start <= frames[0][2] < end:
            continue
        if load_ns:
            # perf script --ns prints CLOCK_MONOTONIC seconds with nine decimals.
            when = Decimal(key[1]) * 1_000_000_000
            if when < load_ns or (next_ns and when >= next_ns):
                continue
        hits[key] = frames[0]
    return hits


def elf_section_bytes(path, section):
    """Return the raw bytes of the named section from an ELF file."""
    secs = subprocess.check_output(["readelf", "-WS", path], env=tool_env(), text=True)
    match = re.search(
        rf"^\s*\[\s*\d+\]\s+{re.escape(section)}\s+\S+\s+[0-9a-fA-F]+\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)",
        secs,
        re.M,
    )
    if not match:
        raise ValueError(f"{path}: missing {section} section")
    off, size = int(match[1], 16), int(match[2], 16)
    data = Path(path).read_bytes()
    if off + size > len(data):
        raise ValueError(f"{path}: {section} section exceeds file size")
    return data[off : off + size]


def elf_text_bytes(path):
    """Return the raw .text section bytes of an ELF file."""
    return elf_section_bytes(path, ".text")


def elf_text_srclines(path):
    """Return normalized addr2line source locations for every byte offset in .text."""
    size = len(elf_text_bytes(path))
    if size == 0:
        raise ValueError(f"{path}: empty .text section")
    out = subprocess.check_output(
        ["addr2line", "-e", str(path), "-j", ".text", *(hex(off) for off in range(size))],
        env=tool_env(), text=True,
    )
    lines = []
    for raw in out.splitlines():
        entry = raw.strip()
        match = re.match(r"^([^:]+):(\d+)(.*)$", entry)
        lines.append(f"{Path(match[1]).name}:{match[2]}{match[3]}" if match else entry)
    if len(lines) != size:
        raise ValueError(f"{path}: expected {size} addr2line entries, got {len(lines)}")
    return tuple(lines)


def read_elf_refs(path):
    refs = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        parts = line.split(maxsplit=1)
        if len(parts) != 2 or parts[0] not in ("before", "after"):
            raise ValueError(f"{path}: invalid ELF reference line {line!r}")
        refs[parts[0]] = Path(parts[1])
    if set(refs) != {"before", "after"}:
        raise ValueError(f"{path}: expected before and after ELF paths")
    return refs


def check_elf(path, offsets, before):
    sections = subprocess.check_output(["readelf", "-WS", path], env=tool_env(), text=True).split()
    if (".eh_frame" in sections) != before or (".eh_frame_hdr" in sections) != before:
        raise ValueError(f"{path}: unexpected unwind sections")
    # Check the line table at actual sampled offsets, independent of the ELF load bias.
    locations = subprocess.check_output(
        ["addr2line", "-e", path, "-j", ".text", *map(hex, offsets)], env=tool_env(), text=True
    ).splitlines()
    loop = "jitmove.pseudo:11" if before else "jitmove.pseudo:21"
    if loop not in locations:
        raise ValueError(f"{path}: no samples on {loop}")
    print(f"  {path.name}: {loop}, {'with' if before else 'without'} unwind info")


def check(args):
    ranges = read_ranges(args.ranges, args.reuse)
    seen_losses = set()
    sampled, _ = perf_script(args.perf, args.data, keep_ip=True, seen_losses=seen_losses)
    phases = {}
    phase_elfs = {}
    dsos = set()
    ok = True
    if count := count_unparsed(sampled):
        print(f"sample IPs: {count} <unparsed> frame(s)", file=sys.stderr)
        ok = False
    for phase, start, end, load_ns in ranges:
        before = phase == "before"
        name = "jitmove_spin" if before or not args.reuse else "jitreuse_spin"
        hits = phase_hits(sampled, start, end, load_ns, ranges[1][3] if before else 0)
        phases[phase] = (name, hits)
        resolved = [
            frame for frame in hits.values()
            if frame[0] == name and Path(frame[1]).name.startswith("jitted-")
        ]
        files = {Path(frame[1]) for frame in resolved}
        dsos.update(files)
        print(f"{phase}: {len(resolved)}/{len(hits)} samples resolve to {name}")
        if len(files) != 1 or len(hits) != len(resolved):
            ok = False
            continue
        elf_file = next(iter(files))
        if args.require_tmp and not str(elf_file).startswith("/tmp/jitted-"):
            print(
                f"{phase}: expected /tmp/jitted-*.so path under --require-tmp, got {elf_file}",
                file=sys.stderr,
            )
            ok = False
            continue
        if args.reuse:
            offsets = {frame[2] - start for frame in resolved}
            elf_path = (
                elf_file
                if elf_file.is_absolute() and elf_file.exists()
                else args.data.parent / elf_file.name
            )
            check_elf(elf_path, offsets, before)
            phase_elfs[phase] = elf_path

    save_elfs = getattr(args, "save_elfs", None)
    compare_elfs = getattr(args, "compare_elfs", None)
    if ok and save_elfs is not None:
        if not args.reuse or set(phase_elfs) != {"before", "after"}:
            raise ValueError("--save-elfs requires --reuse with both phase ELFs")
    if compare_elfs is not None:
        if not args.reuse or set(phase_elfs) != {"before", "after"}:
            print("--compare-elfs requires --reuse with both phase ELFs", file=sys.stderr)
            ok = False
        else:
            refs = read_elf_refs(compare_elfs)
            for phase in ("before", "after"):
                if elf_text_bytes(phase_elfs[phase]) != elf_text_bytes(refs[phase]):
                    print(
                        f"{phase}: generated .text differs between {phase_elfs[phase]} and {refs[phase]}",
                        file=sys.stderr,
                    )
                    ok = False
                elif elf_text_srclines(phase_elfs[phase]) != elf_text_srclines(refs[phase]):
                    print(
                        f"{phase}: generated source-line map differs between {phase_elfs[phase]} and {refs[phase]}",
                        file=sys.stderr,
                    )
                    ok = False
                elif phase == "before":
                    unwind_ok = True
                    for sec in (".eh_frame", ".eh_frame_hdr"):
                        if elf_section_bytes(phase_elfs[phase], sec) != elf_section_bytes(refs[phase], sec):
                            print(
                                f"{phase}: generated {sec} differs between {phase_elfs[phase]} and {refs[phase]}",
                                file=sys.stderr,
                            )
                            unwind_ok = False
                            ok = False
                    if unwind_ok:
                        print(f"  {phase}: .text, source lines, and unwind sections match {refs[phase].name}")
                else:
                    print(f"  {phase}: .text and source lines match {refs[phase].name}")

    expected = 2 if args.reuse else 1
    if len(dsos) != expected:
        print(f"Expected {expected} generated ELF file(s), saw {len(dsos)}", file=sys.stderr)
        ok = False

    require_callers = args.strict or save_elfs is not None or compare_elfs is not None
    for style in STYLES:
        try:
            samples, _ = perf_script(args.perf, args.data, style, seen_losses=seen_losses)
        except RuntimeError as err:
            print(err, file=sys.stderr)
            ok = False
            continue
        if count := count_unparsed(samples):
            print(f"{style}: {count} <unparsed> frame(s)", file=sys.stderr)
            ok = False
        for phase, (name, hits) in phases.items():
            leaves = callers = extra_frames = 0
            bad_chain = None
            for key, frame in hits.items():
                chain = samples.get(key, ())
                if not chain or chain[0][:2] != (name, frame[1]):
                    if bad_chain is None:
                        bad_chain = chain
                    continue
                leaves += 1
                if len(chain) > 1:
                    extra_frames += 1
                    if chain[1][0] == "jitmove_caller":
                        callers += 1
                    if args.reuse and phase == "after" and bad_chain is None:
                        bad_chain = chain
            print(f"  {style} {phase}: jitmove_caller {callers}/{len(hits)}")
            if require_callers:
                if phase == "before" or not args.reuse:
                    if leaves != len(hits) or callers != len(hits):
                        print(
                            f"{style} {phase}: expected {len(hits)} matching leaves and "
                            f"{len(hits)} callers, got {leaves} and {callers}",
                            file=sys.stderr,
                        )
                        ok = False
                elif leaves != len(hits) or extra_frames != 0:
                    detail = f" (example: {bad_chain!r})" if bad_chain is not None else ""
                    print(
                        f"{style} {phase}: expected {len(hits)} single-frame leaves and "
                        f"0 extra frames, got {leaves} leaves and {extra_frames} with extra frames{detail}",
                        file=sys.stderr,
                    )
                    ok = False
    if seen_losses:
        print("jitmove: perf reported lost samples or chunks during replay", file=sys.stderr)
        ok = False
    if ok and save_elfs is not None:
        save_elfs.write_text(
            "".join(f"{phase} {phase_elfs[phase].resolve()}\n" for phase in ("before", "after")),
            encoding="utf-8",
        )
    return ok


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--perf", default="perf")
    parser.add_argument("--reuse", action="store_true", help="check two loads at one address")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="require callers in both phases for move, or only before reuse for --reuse",
    )
    parser.add_argument(
        "--require-tmp",
        action="store_true",
        help="require resolved jitted-*.so paths to live directly under /tmp/jitted-",
    )
    parser.add_argument(
        "--save-elfs",
        type=Path,
        help="write resolved before/after generated ELF paths (with --reuse)",
    )
    parser.add_argument(
        "--compare-elfs",
        type=Path,
        help="require generated .text, source lines, and callers to match saved ELFs (with --reuse)",
    )
    parser.add_argument("data", type=Path, help="injected perf.data")
    parser.add_argument("ranges", type=Path, help="the workload's before/after address ranges")
    args = parser.parse_args()
    try:
        return 0 if check(args) else 1
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as err:
        sys.exit(str(err))


if __name__ == "__main__":
    sys.exit(main())
