# AGENTS.md

Notes for coding agents working in this repository. `README.md` is the
user documentation and the reference for every fixture, target and
recording option. Read the section for the area you touch before
changing it.

## What this repository is

Small programs with known call chains, used to compare perf's two DWARF
unwinders, libunwind and libdw, on the same `perf.data`. Every workload
ends in a hot leaf (usually `spin()`) so nearly every sample has a deep,
known user-space chain. The Python tools record, replay and check the
chains each unwinder recovers.

- `src/<area>/`: fixtures in C, assembly, C++, Rust, Go, OCaml, JIT
  runtimes and other languages. Architecture-specific code is under
  `src/<arch>/`, hand-written CFI under `src/cfi/`.
- `Makefile`: builds everything into `bin/` (intermediate files go in
  `build/`). Requires GNU make 4.3 or newer for grouped targets (`&:`).
- `tools/run.sh` and `tools/run-*.sh`: record with perf, then call
  `tools/compare.py`.
- `tools/compare.py`: replays each recording with both unwinders and
  checks the scenario tables (`SCENARIOS`, `LANDMARK_SCENARIOS`,
  `BOUNDED_STOP_SCENARIOS`, `KNOWN_DIVERGENCES`).
- `tools/check_*.py`: offline ELF/CFI checks that need no perf
  permissions. `check_cases.py` covers x86-64, `check_cross.py` the
  cross-compiled and standalone architecture fixtures, `check_m32.py`
  i386.
- `tools/test_*.py`: unit tests for the tools.
- `experiments/`: standalone experiments with their own scripts and
  README. Some sources there are promoted fixtures built by the
  Makefile (`second-rx-*`, `cfi-register-*`, `namespace-hops`,
  `ffi-callback`), so check the Makefile before you move or change them.
- `bin/`, `build/`, `data/`, `data-small/` are generated and ignored.

## Building and checking

Use `.github/workflows/check-cases.yml` as the reference for the container,
packages and commands. The job runs inside Ubuntu 26.04 on an Ubuntu
24.04 host. Run the following checks before finishing a change.

```sh
make -j2 LLVM_BOLT=llvm-bolt-21 check-cases check-bolt check-arch-edges \
    check-more-edges check-m32-cases
python3 -m unittest discover -s tools
shellcheck tools/*.sh
```

For changes to build rules, fixtures or offline checks, run a clean
build with the CI toolchain. Use a fresh source copy that includes the
pending changes and excludes generated files. Changing `PATH` or make
variables can silently reuse binaries and objects from a previous build.
Changing `BIN` alone still shares intermediates under `build/`.

Check the tool versions in the CI log. The current image installs LLVM
21. On a host with multiple LLVM versions, put `/usr/lib/llvm-21/bin`
first in `PATH` for both the build and the checks. `LLVM_BOLT` selects
only BOLT. Verify the linker and the tools that read its output, since
both can lack support for a new encoding. For example, LLD 21 cannot
index the far addresses in `frame-lld-far`, and llvm-readelf 21 rejects
the wide index even when a newer linker produced it. Exercise both the
fallback and native paths when changing such a fixture.

Targets for optional toolchains (`check-cross-<arch>`, `check-mold`, `check-runtimes`,
`check-host-edges`, `check-upx`, `check-dwfl*`) and anything that records
with perf need tools or permissions that may be missing locally. Run them
when the change touches that area and they are available. Otherwise say
which checks you could not run rather than claiming success.

Recording requires a perf built with both libdw and libunwind
(`PERF=/path/to/perf`). Never claim a perf-recorded result you did not
observe.

## Adding a fixture

A new fixture usually touches all of these (see e.g. commits `1d1134f`,
`a2db702`, `df1006e`):

1. Source in `src/<area>/`, starting with the SPDX/copyright header and a
   comment that states the expected call chain of each scenario
   (`main -> outer -> ... -> spin`). Keep the frames visible in optimized
   builds (`noinline`, `noipa`, `volatile` sinks, real recursive calls).
   Most workloads take the round count (`tools/run.sh` passes `$ROUNDS`)
   and an optional scenario name on the command line. They check their
   own results and exit nonzero on failure.
2. `Makefile` rule into `bin/`, added to the relevant variable or group
   target (`TOOLCHAIN_CASES`, `check-cases` prerequisites, `cross-*`,
   `.PHONY`).
3. Offline check in `tools/check_cases.py` (or `check_cross.py`) that
   verifies the property the fixture exists for: the CFI opcode, FDE
   layout, ELF segment, symbol placement, call instruction. These run in
   CI, so prefer them over properties only visible with perf.
4. Expected chain in `tools/compare.py`. Use `SCENARIOS` for exact chains
   and `LANDMARK_SCENARIOS` when intervening frames may vary.
5. `program:scenario` pair in the `case` list in `tools/run.sh`, plus
   argument handling if the workload needs any. Add the program to the
   discovery exclusion list there if it must not run in a default
   `tools/run.sh` (standalone cross-arch binaries, opt-in cases).
6. `README.md`: a table row or section with the `make` and `SCENARIO=...
   tools/run.sh` commands, and an updated program count or target list
   where one exists. Update the Architecture support table when coverage
   for an architecture changes.
7. Unit tests in `tools/test_*.py` when tool logic changes.

## Fixture design rules

These come from the review history of the existing checks.

- Check the caller sequence, not just completion. Two unwinders that skip
  the same frame can both reach `_start`. Require each expected caller in
  order.
- Count samples by their recorded instruction pointer, so samples with an
  empty chain still count as failures. A scenario with zero qualifying
  samples fails.
- Provide a positive control next to each negative or edge case (same
  code with full CFI, a single mapping, an indexed variant) so a failure
  can be attributed on the same host.
- The default mode of `compare.py` demands full ground-truth recovery
  from both backends, so fixes in perf, libunwind or elfutils show up
  immediately. Record known current-backend behavior only in
  `KNOWN_DIVERGENCES`, or `EMPTY_CHAIN_DIVERGENCES` for bounded-stop
  scenarios (both used with `--expect-current`), and list it in the
  `--expect-current` paragraph under "Scenario checks" in the README.
- Do not weaken a check to make a currently failing unwinder pass. A
  fixture that exposes a bug is expected to fail until the bug is fixed.
- Keep the stack dump in mind: the default recording uses
  `--call-graph dwarf,65528`. State in the source comment when a fixture
  depends on what fits in the dump.

## Style

- Every source, script and Makefile starts with the same
  `SPDX-License-Identifier: MIT` and copyright lines as the existing
  files, in the file's comment syntax (`experiments/` and data files
  excepted). Copy them from a neighboring file.
- Python: standard library only, `python3`, match the surrounding code.
  Shell: `bash` with `set -euo pipefail`, tabs for indentation, overrides
  through environment variables with defaults (`${VAR:-default}`).
- README prose: short, plain sentences describing what a fixture
  exercises and how to run it. Do not put dated measurements, perf
  versions or "findings" in the README; those belong in commit messages.
  The exception is the "TODO or decision" column title of the
  Architecture support table, which gives the month the column was last
  checked against upstream ("checked Dec 2026"). Update it when you
  recheck the column.
  Remove a TODO item once it is done.

## Commits

Commit only when asked. Follow the existing log:

- Subject in the imperative, about 50 to 72 characters, no trailing
  period (`Add nested sigaltstack signal and swapcontext fixtures`).
  A `file: ` prefix is fine for single-file changes
  (`compare.py: preserve samples with duplicate timestamps`).
- Body wrapped at 72 columns, in short paragraphs explaining what the
  fixture or change exercises and why. Avoid long unwrapped lines and
  file-by-file lists.
- Live perf results, tool versions and per-backend sample counts
  (`libunwind 43/43 vs libdw 0/43`) go in the commit body when relevant.
- Add a `Co-Authored-By:` trailer for agent-authored commits.
