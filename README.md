# perf DWARF backtrace test programs

Small programs in several languages with known call chains, used to compare
perf's two DWARF unwinders, libunwind and libdw, on the same `perf.data`.

## Programs

Every workload cycles through scenarios that end in a hot `spin()` loop, so
nearly every sample has a deep, known user space call chain. See the comment
at the top of each source file for the expected chains.

| Source | Scenarios |
|---|---|
| `src/c/workload.c` + `libwork.c` | recursion, `qsort()` callback through libc, calls across a shared library and back, signal handler, `alloca()` frame, pthread |
| `src/c/corner.c` + `plugin.c` | tail call, hot/cold split function (`foo.cold`), stack realignment (gcc DRAP, CFA expressions), 96 KiB frame (larger than the stack dump), 65000 B frame (near stack dump boundary), 3000 deep recursion, handler on `sigaltstack`, nested signal (`SIGUSR1` → `SIGUSR2` on `sigaltstack`), `makecontext`/`swapcontext` coroutine, two plugins `dlopen()`ed alternately at the same address, `noreturn` call as the last instruction, vdso, `fork()`, `fork()`+`execv()`, inlined functions, thread with `PTHREAD_STACK_MIN` stack |
| `src/cpp/workload.cpp` | template recursion, `std::function` lambda, virtual call, multiple & virtual inheritance thunks, `std::sort` comparator, destructor running during exception unwinding, `std::thread`, C++20 coroutine |
| `src/rust/` | recursion, generics, closures, `dyn` trait call, `sort_by`, iterator adapters, `Drop` during panic unwinding, `std::thread`, `extern "C"` FFI, `async` future |
| `src/go/` | recursion, closure, interface call, `sort.Slice`, goroutine, goroutine stack growth (`runtime.morestack`), deferred call during panic |
| `src/gocgo/` | Go to C (`asmcgocall` switches to the system stack), C calling back into Go, Go callback from a C pthread |

Build variants (`make`), 61 programs:

| Binary | Notes |
|---|---|
| `c-gcc-{O0,O1,O2,O3,Os,Og}`, `c-clang-{O0,O1,O2,O3,Os,Oz}` | `.eh_frame` CFI, PIE |
| `c-gcc-O2-fp` | frame pointers in addition to CFI |
| `c-gcc-O2-nopie` | ET_EXEC |
| `c-gcc-O2-static` | static; gcc does not emit `.eh_frame_hdr` for `-static` |
| `c-gcc-O2-debugframe` | no `.eh_frame` for the program code, CFI only in `.debug_frame` |
| `c-gcc-O2-debugframe-split` | as above, `.debug_frame` only in a separate file found through `.gnu_debuglink` |
| `c-gcc-O2-debugframe-gz` | as above, `.debug_frame` compressed (`SHF_COMPRESSED`, zlib) |
| `c-gcc-O2-fp-nocfi` | no CFI at all, frame pointers only |
| `c-gcc-O2-lto`, `c-clang-O2-lto` | LTO (clang with lld) |
| `c-gcc-O2-{gold,lld,mold}` | other linkers: lld and mold map the text with `p_vaddr != p_offset`, gold puts it in the first segment |
| `c-gcc-O2-debugframe-mold` | `.debug_frame` only, linked with mold |
| `c-gcc-O2-static-mold` | static, with mold's default `.eh_frame_hdr` |
| `corner-gcc-*`, `corner-clang-*` | the same optimization levels as `c-*`, plus `-fp`, `-debugframe`, `-fp-nocfi`, `-mold` |
| `cpp-{gcc,clang}-{O0,O1,O2,O3,Os}` | |
| `rust-debug`, `rust-opt1`, `rust-release`, `rust-opts`, `rust-lto` | opt-level 0, 1, 3, s, and 3 with fat LTO; linked with lld (rustc default) |
| `rust-release-fp` | `-C force-frame-pointers=yes` |
| `go`, `go-noopt` | Go has no `.eh_frame`, only (zlib compressed) `.debug_frame`; `-gcflags=all='-N -l'` |
| `gocgo` | cgo; the C code has `.eh_frame` |

### Additional toolchain cases

`make -j toolchain-cases` builds 37 additional x86-64 programs into `bin/`.
This target uses GNU binutils with SFrame and `-z nosectionheader` support,
LLVM with `llvm-mc --large-code-model`, `llvm-objcopy --compress-sections`,
and lld's 64-bit unwind index support, `xz` for `.gnu_debugdata`, and mold
with native debug-file separation. Run `make bin/<program>` to build an
individual case.

| Binary | Notes |
|---|---|
| `c-gcc-O2-debugframe-{zlib-gnu,zstd}` | legacy `.zdebug_frame` or Zstandard-compressed `.debug_frame` in the executable and shared library |
| `c-gcc-O2-debugframe-{dwarf4,dwarf5}` | `.debug_frame` v3 (`-gdwarf-4`) vs v4 (`-gdwarf-5`, with `address_size`/`segment_selector_size` CIE fields) |
| `c-gcc-O2-stripped`, `c-gcc-O2-minidebuginfo` | `strip --strip-all` (no `.symtab`, `.eh_frame` intact) and stripped with embedded XZ `.gnu_debugdata` MiniDebugInfo |
| `c-gcc-O2-debugframe-mold-{split,objcopy}` | same mold-linked workload with `.debug_frame` in a native `.dbg` file or an objcopy `.debug` file |
| `c-gcc-O2-no-eh-frame-hdr` | dynamic PIE and shared library with `.eh_frame` and no index |
| `c-gcc-O2-cfi-{exe,dso}` | frame pointers in both objects, with CFI for workload code only in the executable (`exe`) or only in `libwork` (`dso`) |
| `c-gcc-O2-sectionless-{bfd,mold}` | C workload and libwork in one executable with no section headers and a `PT_GNU_EH_FRAME` segment |
| `c-gcc-O2-sstrip-{lld,static}` | `sstrip`-style post-link sectionless binaries (`tools/sstrip.py -z`) with trailing NUL truncation and non-zero `e_shentsize` |
| `c-gcc-O2-static-hdr-{bfd,gold,lld}`, `c-gcc-O2-static-pie` | static programs with an unwind index |
| `c-clang-O2-{lld,gas,bbsections}` | Clang's integrated assembler, GNU as, or Clang basic-block sections, all linked with lld |
| `corner-gcc-O2-stackclash` | `corner.c` built with `-fstack-clash-protection` (stack probing loops in large frames) |
| `frame-lld-{near,far}` | identical fixed-length assembly workload with 32-bit or 64-bit `.eh_frame_hdr` table entries |
| `frame-sframe-{mixed,only}` | the same assembly workload with SFrame and DWARF CFI, or SFrame alone |
| `cfi-edge`, `cfi-edge-debugframe` | hand-crafted x86-64 CFI edge cases in `.eh_frame` or `.debug_frame`: `.cfi_signal_frame` at function offset 0, `DW_CFA_register` (`%rip` in `%rbx`), nested `DW_CFA_remember_state`/`DW_CFA_restore_state`, `DW_CFA_def_cfa_expression`/`DW_CFA_expression`/`DW_CFA_val_expression`, and hot prologue/epilogue transitions |
| `cfi-cycle` | robustness/negative CFI cases: self-referential CFA/RA cycle and unmapped return address |
| `dynamic-corner` | anonymous `mmap` JIT stubs (with and without FP), unlinked `(deleted)` `dlopen` DSO, and `dlmopen(LM_ID_NEWLM)` |
| `splitstack-gcc`, `splitstack-gcc-control` | recursion with segmented or contiguous stacks, with a count of stack address discontinuities |
| `icf-clang-{control,gold,lld,mold}` | two callers of `spin()` with distinct addresses in the control and identical code folding in the linker variants |

`make check-cases` builds representative GCC and Clang `-O2` fixtures
and uses `objdump` and `readelf` to check that recursion, stack-frame sizes,
and selected hand-written CFI rules survive in the resulting binaries.
It needs no perf sampling permissions.

## Running

```
make -j
PERF=/path/to/perf tools/run.sh            # all programs
PERF=/path/to/perf tools/run.sh go c-gcc-O2 # some programs
tools/compare.py --perf /path/to/perf data/*.data   # re-compare existing data
```

perf must be built with both libdw and libunwind (`LIBUNWIND=1`). Set
`LD_LIBRARY_PATH` for a libunwind outside the system paths. `run.sh` records
`cycles:u` with `--call-graph dwarf,65528` (override with `EVENT`, `STACK`,
`FREQ`, `ROUNDS`, `DATA` for the output directory, and `RECORD_PERF` to
record with another perf).

`compare.py` reports each `perf.data` with `unwind.style=libunwind` and with
`unwind.style=libdw` with nanosecond timestamps. It pairs samples by TID,
timestamp, and occurrence of that pair, then compares user space chains frame
by frame. Unnamed frames are compared by instruction pointer.

- `same`: identical chains
- `lu<dw` / `dw<lu`: one chain is a strict prefix of the other (that unwinder stopped early)
- `diverge`: the chains differ at some frame
- `complete`: the outermost frame is a stack root (`_start`, `clone3`, `start_thread`, `runtime.goexit`, ...)

followed by the most common difference patterns per program with an example.

### Checking CFI scenarios

Record one scenario with `SCENARIO=signal_entry` or `SCENARIO=reg_ra`.
The runner accepts `cfi-edge` and `cfi-edge-debugframe` and saves the recording
as `data/<program>.<scenario>.data`. Each backend must recover the expected
sequence from `spin` through `main` in every sample in `spin`. A mismatch
or a backend with zero qualifying samples makes the check exit nonzero.

```sh
make bin/cfi-edge
SCENARIO=signal_entry PERF=/path/to/perf tools/run.sh cfi-edge
tools/compare.py --perf /path/to/perf --scenario signal_entry data/cfi-edge.signal_entry.data
```

### Memory checking

`tools/memcheck.py` runs `perf script` with each unwinder over the given
`perf.data` files, either with a perf built with ASan and UBSan, or under
valgrind memcheck (`--valgrind`), and lists the distinct reports (kind and top
frames) with the runs they appeared in. With `--logdir`, each invocation
saves its logs in a fresh subdirectory.

```
# perf and libunwind with -fsanitize=address,undefined; ASan enables
# perf's reference count checking (REFCNT_CHECKING) as well.
make -C tools/perf O=/tmp/perf-asan DEBUG=1 LIBUNWIND=1 LIBUNWIND_DIR=/tmp/lu-asan \
	EXTRA_CFLAGS='-fno-omit-frame-pointer -fsanitize=address,undefined'
LD_LIBRARY_PATH=/tmp/lu-asan/lib tools/memcheck.py --perf /tmp/perf-asan/perf data/*.data

# valgrind is slow; record a smaller set first
ROUNDS=3 DATA=data-small PERF=/path/to/perf tools/run.sh
tools/memcheck.py --valgrind --perf /path/to/perf data-small/*.data
```

## Findings (2026-11-30)

perf from `tommi/perf-libunwind-fixes` (v7.4-rc5 + libunwind fixes), libunwind
git 869ef603 with `--enable-debug-frame`, elfutils from Ubuntu 24.04, x86_64.

```
program        samples   same  lu<dw  dw<lu  complete lu/dw
c-* (6 other builds)    100%                99.7-100% both
c-gcc-O2-fp-nocfi  3621  29.0%  71.0%   0.0%   28.7%/ 99.7%
c-gcc-O2-static    2176   7.6%  92.4%   0.0%   13.4%/ 99.7%
cpp-gcc/clang-O2   2270   100%                99.8%/ 99.8%
go                 1399  99.4%   0.0%   0.6%   96.6%/ 96.6%
rust-release       3742  23.6%   0.0%  76.3%   99.7%/ 23.4%
```

With CFI in `.eh_frame` or `.debug_frame`, both unwinders agree exactly for
C, C++ (including samples during exception unwinding) and Go. The differences:

1. **libdw, lld-linked binaries (rust-release)**: libdw fails with
   "address range overlaps an existing module" and returns an empty chain for
   76% of the samples. `__report_module()` in `util/unwind-libdw.c` passes
   `map__start() - map__pgoff()` of the sampled map as the module load bias.
   That is only right when `p_vaddr == p_offset` for the segment; with lld the
   text segment has `p_vaddr - p_offset == 0x1000`, so the module is reported
   at the wrong base and a later report from another segment overlaps it.
   The load bias is the lowest `start - pgoff` among the dso's maps (the
   kernel maps the whole image at offset 0 first).

2. **libunwind, no `.eh_frame_hdr` (c-gcc-O2-static)**: perf's libunwind
   `find_proc_info()` only uses the `.eh_frame_hdr` search table or
   `.debug_frame`, so a binary with only `.eh_frame` (static gcc binaries)
   gets no CFI and libunwind stops after the sampled frame. libdw parses
   `.eh_frame` directly.

3. **libunwind frame pointer fallback (c-gcc-O2-fp-nocfi)**: libunwind stops
   after one frame pointer step. This is a libunwind regression from
   ffede97b ("Refactored x86_64/Gstep.c"): `_try_rbp_frame_walk()` sets
   `loc[RSP] = DWARF_MEM_LOC(c, cur_rbp + 16)` instead of `DWARF_VAL_LOC`,
   loading the CFA from memory, so the next step rejects the real frame
   pointer as being below the CFA. With that changed to `DWARF_VAL_LOC`,
   `same` goes from 29% to 93%.

4. **libunwind, dso without any unwind info (remaining 7% of c-gcc-O2-fp-nocfi)**:
   perf's `__libunwind__find_proc_info()` returns `-EINVAL` when a dso has
   neither `.eh_frame_hdr` nor `.debug_frame` (here `libwork.so` built
   without CFI). libunwind only uses its frame pointer fallback for
   `-UNW_ENOINFO`, so the step fails instead.

5. **libunwind, Go thread root**: after `runtime.clone.abi0` libunwind adds
   one bogus `[unknown] [anon]` frame (8 samples); libdw stops.

Not unwinder differences: `[unknown]` frames in C++ are the `std::thread`
trampoline in the distro `libstdc++` without symbols, and appear with both
unwinders.

## Status of the findings

- 1 (libdw base for lld): fixed by "perf unwind-libdw: Fix module base for
  lld-linked binaries"; rust-release is now 100% the same.
- 3 (libunwind rbp walk): fixed by "x86_64: fix the CFA after an %rbp frame
  walk fallback step" in libunwind, with a new x64-test-rbp-fallback test.
- 4 (-EINVAL vs -UNW_ENOINFO): fixed by "perf unwind-libunwind: Return
  -UNW_ENOINFO when no unwind info is found". With both 3 and 4,
  c-gcc-O2-fp-nocfi is 100% the same.
- 2 (no .eh_frame_hdr) is open. Since fix 4, libunwind applies its fallback
  heuristics there, so c-gcc-O2-static now shows partial, sometimes frame
  skipping chains (20% "diverge") instead of stopping at the sampled frame.
- 5 (Go thread root) is open.
