# perf DWARF backtrace test programs

Small programs in several languages with known call chains, used to compare
perf's two DWARF unwinders, libunwind and libdw, on the same `perf.data`.
Every workload ends in a hot leaf, usually `spin()`, so nearly every sample
has a deep, known user-space chain. `tools/run.sh` records each program,
and `tools/compare.py` replays the recording with both unwinders and checks
the chains against the expected callers.

## Requirements

- GNU make 4.3 or newer (for grouped targets, `&:`).
- GCC, Clang, binutils (including gold), lld and mold for the default
  C and C++ programs.
- Rust 1.66 or newer and Go 1.14 or newer for the default Rust and Go
  programs.
- Python 3.9 or newer for the tools, 3.10 or newer for their unit tests.
- For recording, a perf built with both libdw and libunwind
  (`LIBUNWIND=1`).

Optional cases name the compilers, runtimes and libraries they need in
their own sections.

## Architecture support

The table lists every architecture in the kernel's `arch/` directory.
The perf column shows whether perf can record DWARF call chains there:
the kernel must select `HAVE_PERF_USER_STACK_DUMP` to save user registers
and stack, and perf must map the registers for a backend
(`LIBUNWIND_ARCHS` in `tools/perf/Makefile.config`, and
`tools/perf/util/perf-regs-arch/` for libdw). The last column also marks
upstream kernel support that is shrinking: an "Odd Fixes" port in
`MAINTAINERS`, or deprecated and removed parts of an architecture.

| Architecture | perf DWARF unwinding | Coverage here | TODO or decision (checked Dec 2026) |
|---|---|---|---|
| `x86`: x86-64 | libunwind, libdw | primary target: every default program and most edge cases | record `apx-edge` and `shstk-edge`, which need a CPU with APX or CET shadow stacks |
| `x86`: i386 | libunwind, libdw | C workload, `corner`, `edge-m32`, `datarel-m32` | shrinking upstream: 32-bit x86 kernels lost 486, TSC-less 586 and `HIGHMEM64G` support. i386 programs on an x86-64 kernel (`IA32_EMULATION`), as used here, are not affected |
| `x86`: x32 | x86-64 register set | `edge-x32` (offline check only) | x32 intentionally ignored in this project |
| `arm64` | libunwind, libdw | C workload variants, PAC workload, edge cases for SVE, SME, GCS, PAC, shadow call stack and large frames | big-endian arm64 has been removed upstream and is not covered |
| `arm` | libunwind, libdw | armhf (ARMv7, hard float) C workload variants, including `.ARM.exidx`-only and ARM-mode frame pointers, EHABI opcode, `.ARM.exidx` and interworking edge cases | shrinking upstream: the port is "Odd Fixes", and BE8, OABI and ARMv4/v5-era platforms are deprecated or scheduled for removal. ARMv7 EABI programs, as used here, are not affected. Soft-float `armel` and AArch32 tasks on an arm64 kernel are not covered |
| `riscv` | libunwind, libdw | riscv64 C workload variants, RV64GC fallback cases, standalone Zcmp, Zcmt and Zicfiss binaries, one RV32 case | RV32 has only `edge-riscv32-cjal` |
| `s390` | libunwind, libdw | s390x C workload variants, `edge-s390x`, `edge-s390x-frames` | 31-bit compat user space has been removed upstream |
| `loongarch` | libunwind, libdw | loongarch64 C workload variants, `edge-loongarch64` | |
| `powerpc` | libunwind (native builds link ppc64; ppc32 as an extra replay backend), libdw | ppc64le C workload variants, `edge-ppc64le`, `edge-ppc64le-savegpr` | big-endian ppc64 (ELFv1) and ppc32 are not covered |
| `mips` | libunwind, libdw | none | intentionally ignored in this project |
| `csky` | libdw only | none | not covered: there is no libunwind backend to compare against |
| `alpha` | kernel saves user registers and stack, perf maps no registers | none | intentionally left out: the port is "Odd Fixes" |
| `parisc` | kernel saves user registers and stack, perf maps no registers | none | out of scope until perf can unwind it |
| `arc` | perf events, but no user register and stack dump | none | out of scope |
| `hexagon` | perf events, but no user register and stack dump | none | out of scope |
| `sh` | perf events, but no user register and stack dump | none | out of scope |
| `sparc` | perf events, but no user register and stack dump | none | out of scope |
| `um` | perf events, but no user register and stack dump | none | out of scope |
| `xtensa` | perf events, but no user register and stack dump | none | out of scope |
| `m68k` | no perf events | none | out of scope |
| `microblaze` | no perf events | none | out of scope |
| `nios2` | no perf events | none | out of scope |
| `openrisc` | no perf events | none | out of scope |

An x86-64 host builds every case, using the cross compilers named in
[Other architectures](#other-architectures) for the other targets, which
are checked offline. Recording them needs a perf built for the target on
native hardware. QEMU user mode runs the programs, but perf on the host
samples QEMU, not the guest code.

## Running

```sh
export PERF=/path/to/perf                    # built with libdw and libunwind
make -j
tools/run.sh                                 # all programs
tools/run.sh go c-gcc-O2                     # some programs
SCENARIO=c_shlib tools/run.sh c-gcc-O2       # one scenario
tools/compare.py --perf "$PERF" data/*.data  # re-compare existing data
```

The examples in this file assume that `PERF` is exported as above. Set
`LD_LIBRARY_PATH` for a libunwind outside the system paths. `run.sh` records
`cycles:u` with `--call-graph dwarf,65528` (override with `EVENT`, `STACK`,
`FREQ`, `ROUNDS`, `DATA` for the output directory, and `RECORD_PERF` to
record with another perf).

`compare.py` reports each `perf.data` with `unwind.style=libunwind` and with
`unwind.style=libdw` with nanosecond timestamps, disabling debuginfod. Pass
`--symfs DIR` to replay against a saved rootfs and `--no-inline` to disable
inline frame expansion. It pairs samples by TID,
timestamp, and occurrence of that pair, then compares user space chains frame
by frame. Unnamed frames are compared by instruction pointer. The replay
prints perf's loss warnings once per recording. The counts below cover
only the samples that reached the file.

- `same`: identical chains
- `lu<dw` / `dw<lu`: one chain is a strict prefix of the other (that unwinder stopped early)
- `diverge`: the chains differ at some frame
- `complete`: the outermost frame is a stack root (`_start`, `clone3`, `start_thread`, `runtime.goexit`, ...)

followed by the most common difference patterns per program with an example.

### Scenario checks

With `SCENARIO` set, `run.sh` records one named case of each listed
program as `data/<program>.<scenario>.data`, and `compare.py --scenario`
checks the chains of both unwinders. It selects samples by their recorded
instruction pointer, so an empty chain counts as a miss, and a recording
with no samples in the leaf fails. An `<unparsed>` frame in the recorded
IPs or either unwinder's output fails the scenario. The `unparsed lu/dw`
columns count such frames in each unwinder's output. There are three
kinds of check:

- Exact chains: every sample in the leaf must unwind through the
  expected callers, in order, in both backends.
- Landmarks: the report counts how many samples reach each expected
  caller in order, allowing other frames in between. `c_pthreads`, `cache_stress`,
  `compact_debug`, `coroutine_migrate`, `cpp_inlines`, `dwp_mixed`, `ffi_sysv`, `ffi_win64`,
  `fp_altstack`, `ifunc_eager`, `ifunc_lazy`, `newline_dso`, `plain_dso`,
  `plugin_lifecycle`, `second_rx`, `shstk_signal`, `sig_nested`,
  `vdso_syscall`, `x86_sa_restorer` and `x86_sa_restorer_adj` fail when a
  backend misses the last landmark in any
  sample. The other landmark scenarios only report the counts.
- Bounded stops, for invalid CFI and for the `swapcontext` context
  root: each backend must keep every sample and stop within the allowed
  callers after a minimum number of frames.

By default, exact chains, required landmarks and bounded stops demand
the expected result from both backends, so a fix in perf, libunwind or
elfutils shows up as a passing check. Pass
`--expect-current` to `compare.py` to check the known current behavior
instead for `skip_end`, `steps_over`, `stack_mid`, `stack_over`,
`div_zero`, `mod_zero`, `zpr_uleb`, `ebp_zero_outer`, `ppc_local`,
`noncontig_dso`, `dso_reuse`, `jit_fp`, `jit_nofp`, `val_expr_reg_opreg`, `reg_chain`, `pcrel_sleb` and
`entry_start`.
For the bounded stops `stack_over`, `div_zero` and `mod_zero`, it also
accepts an empty libunwind chain. A missing sample or a nonempty chain
below the required minimum still fails.

### Offline checks

The `check-*` targets build fixtures and verify, without perf or sampling
permissions, the ELF and CFI property each fixture exists for.

| Target | Fixtures |
|---|---|
| `check-cases` | x86-64 (`tools/check_cases.py`) |
| `check-bolt` | BOLT-rewritten C workload |
| `check-m32-cases` | i386 (`tools/check_m32.py`) |
| `check-arch-edges`, `check-more-edges` | standalone s390x, LoongArch, ppc64le, armhf, x32 and AArch64 binaries, and the x86-64 `cfi-jump` |
| `check-cross-<arch>` | cross-compiled C workloads (`tools/check_cross.py`) |
| `check-mold` | optional mold-linked `--compact-debug`, `--separate-debug-file`, PIE uprobe bias, `--execute-only`, and empty-FDE `.eh_frame_hdr` tombstones (`tools/check_mold.py`); requires `mold` >= 3.1 for `--compact-debug` and is not run in GitHub Actions CI (Ubuntu 26.04 ships `mold` 2.40.4) |
| `check-host-edges`, `check-runtimes`, `check-upx`, `check-dwfl-sources`, `check-dwflst-*` | optional cases that need extra tools or run on the host |

On pushes and pull requests, GitHub Actions runs `check-cases`,
`check-bolt`, `check-arch-edges`, `check-more-edges` and
`check-m32-cases`. It also runs `python3 -m unittest discover -s tools`
and `shellcheck tools/*.sh`.

`make check-cases` builds representative GCC and Clang `-O2` fixtures
(requiring `gcc`, `g++`, `clang`, `clang++`, `lld`, `llvm-readelf`,
`llvm-dwarfdump`, `llvm-dwp`, `llvm-symbolizer`, binutils, and `libffi`
development files)
and checks recursion, indirect virtual calls, callback frames, stack sizes,
and hand-written CFI with `objdump` and `readelf`. It uses `llvm-readelf`
to verify which overlapping FDE the index selects. It exercises direct and
explicit-loader launches for `dynamic-corner` and the three `nofile` memfd
cases, and verifies that `corner` reports a failed child exec. It also
decodes the patched `.eh_frame_hdr` tables and checks the lazily bound IFUNC
slot and the non-zero load bases.

The CFI checks read the rules from `readelf`. For most x86-64 fixtures,
`check-cases` also decodes `.eh_frame` with `llvm-dwarfdump` and requires
both tools to list the same FDEs and rows with the same CFA and register
rules, so that a check does not rest on one decoder. Expressions compare
only by kind, since the tools print their operands differently. `llvm-dwarfdump` cannot decode `cfi-expr-edge`
(`DW_CFA_GNU_negative_offset_extended`) or `cfi-sized-aug`, GNU `readelf`
cannot decode `cfi-pcrel-sleb` (`DW_EH_PE_sleb128`), and `llvm-dwarfdump`
ignores the augmentation data of `.debug_frame` CIEs, so those are left out. The
tools differ on the offset that `DW_CFA_def_cfa_register` keeps after a
CFA expression, which DWARF leaves undefined, so the comparison skips
`cfi_def_cfa_after_expr`.

### Saved baselines

Save a successful comparison and check later recordings with the same
filenames and scenario. Use a separate JSON file for each scenario.

```sh
tools/compare.py --perf "$PERF" --scenario c_shlib --write-baseline shlib.json data/*.c_shlib.data
tools/compare.py --perf "$PERF" --scenario c_shlib --baseline shlib.json --tolerance 2 \
    data/*.c_shlib.data
```

The check fails if agreement or completion drops, or if divergence,
shorter chains or samples containing unknown frames increase by more than
the tolerance (default 5 percentage points). Add `--depth-tolerance 0.5`
to fail if either unwinder loses more than half a frame on average. By
default, mean depths and sample counts are informational. Missing, extra
or duplicate recording names, empty recordings, unpaired samples and
reports without user frames fail the check. Scenario checks still apply.

## Programs

Without a scenario argument, most workloads cycle through a default set
of scenarios. Some cases, such as `stack_dump` in `cfi-edge`, run only
when named. The source comments give the expected chains.

| Source | Scenarios |
|---|---|
| `src/c/workload.c` + `libwork.c` | recursion, `qsort()` callback through libc, calls across a shared library and back, signal handler, `alloca()` frame, pthread |
| `src/c/corner.c` + `plugin.c` | tail call, hot/cold split function (`foo.cold`), stack realignment (gcc DRAP, CFA expressions), 96 KiB frame (larger than the stack dump), 65000 B frame (near stack dump boundary), 3000 deep recursion, handler on `sigaltstack`, nested signal (`SIGUSR1` → `SIGUSR2` on `sigaltstack`), `makecontext`/`swapcontext` coroutine, two plugins `dlopen()`ed alternately at the same address, `noreturn` call as the last instruction, vdso, `fork()`, `fork()`+`execv()`, inlined functions, thread with `PTHREAD_STACK_MIN` stack |
| `src/cpp/workload.cpp` | template recursion, `std::function` lambda, virtual call, multiple & virtual inheritance thunks, `std::sort` comparator, destructor running during exception unwinding, `std::thread`, C++20 coroutine |
| `src/rust/` | recursion, generics, closures, `dyn` trait call, `sort_by`, iterator adapters, `Drop` during panic unwinding, `std::thread`, `extern "C"` FFI, `async` future |
| `src/go/` | recursion, closure, interface call, `sort.Slice`, goroutine, goroutine stack growth (`runtime.morestack`), deferred call during panic |
| `src/gocgo/` | Go to C (`asmcgocall` switches to the system stack), C calling back into Go, Go callback from a C pthread |

`make` builds 61 programs:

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
| `cpp-{gcc,clang}-{O0,O1,O2,O3,Os}` | C++20 with coroutines when supported by the compiler and standard library, C++11 otherwise |
| `rust-debug`, `rust-opt1`, `rust-release`, `rust-opts`, `rust-lto` | opt-level 0, 1, 3, s, and 3 with fat LTO; linked with lld (rustc default) |
| `rust-release-fp` | `-C force-frame-pointers=yes` |
| `go`, `go-noopt` | Go has no `.eh_frame`, only (zlib compressed) `.debug_frame`; `-gcflags=all='-N -l'` |
| `gocgo` | cgo; the C code has `.eh_frame` |

### Additional toolchain cases

`make -j toolchain-cases` builds additional x86-64 programs into `bin/`.
This target uses GNU binutils with SFrame and `-z nosectionheader` support,
LLVM with `llvm-mc --large-code-model`, `llvm-objcopy --compress-sections`,
`llvm-dwarfdump` and lld, `xz` for `.gnu_debugdata`, and mold
with native debug-file separation. Run `make bin/<program>` to build an
individual case.

| Binary | Notes |
|---|---|
| `c-gcc-O2-debugframe-{zlib-gnu,zstd}` | legacy `.zdebug_frame` or Zstandard-compressed `.debug_frame` in the executable and shared library |
| `c-gcc-O2-debugframe-{dwarf4,dwarf5}` | `.debug_frame` v3 (`-gdwarf-4`) vs v4 (`-gdwarf-5`, with `address_size`/`segment_selector_size` CIE fields) |
| `c-gcc-O2-stripped`, `c-gcc-O2-minidebuginfo` | `strip --strip-all` (no `.symtab`, `.eh_frame` intact) and stripped with embedded XZ `.gnu_debugdata` MiniDebugInfo |
| `c-gcc-O2-align8-buildid` | C workload and shared library with an 8-byte aligned `.note.gnu.build-id` section (`src/c/align8_buildid.S`) |
| `c-gcc-O2-debugframe-mold-{split,objcopy}` | same mold-linked workload with `.debug_frame` in a native `.dbg` file or an objcopy `.debug` file |
| `c-gcc-O2-xonly-mold` | mold-linked PIE with `--execute-only` (`PF_X`-only `PT_LOAD`), CFI-less `.plt`, local zero-sized `$plt` symbols, and a 32-byte `--build-id=fast` note |
| `compact-mold-{control,compact,split,compact-split}` | mixed DWARF 4 and DWARF 5 workload with dead functions under `--gc-sections`, linked with mold with and without `--compact-debug` and `--separate-debug-file` |
| `c-gcc-O2-no-eh-frame-hdr` | dynamic PIE and shared library with `.eh_frame` and no index |
| `c-gcc-O2-cfi-{exe,dso}` | frame pointers in both objects, with CFI for workload code only in the executable (`exe`) or only in `libwork` (`dso`) |
| `c-gcc-O2-base-{exe,dso}` | position-independent program (lld `--image-base`) or `libwork` (GNU ld `-Ttext-segment`) whose first `PT_LOAD` is at `0x10000000` or `0x20000000` instead of 0 |
| `c-gcc-O2-sectionless-{bfd,mold}` | C workload and libwork in one executable with no section headers and a `PT_GNU_EH_FRAME` segment |
| `c-gcc-O2-sstrip-{lld,static}` | `sstrip`-style post-link sectionless binaries (`tools/sstrip.py -z`) with trailing NUL truncation and non-zero `e_shentsize` |
| `c-gcc-O2-static-hdr-{bfd,gold,lld}`, `c-gcc-O2-static-pie` | static programs with an unwind index |
| `c-clang-O2-{lld,gas,bbsections}` | Clang's integrated assembler, GNU as, or Clang basic-block sections, all linked with lld |
| `corner-gcc-O2-stackclash` | `corner.c` built with `-fstack-clash-protection` (stack probing loops in large frames) |
| `c-clang-O2-fp` | frame pointers in the executable and shared library, including the hot leaf, for deferred callchains |
| `alias-zero`, `alias-sized` | a global function and a weak alias at the same address, without and with explicit sizes |
| `frame-lld-{near,id32,wide,far}` | identical fixed-length assembly workload with a 20-byte SHA-1 ID, a 32-byte build ID, 64-bit table entries at a near address, or 64-bit header and table entries past 4 GiB |
| `frame-sframe-{mixed,only}` | the same assembly workload with SFrame and DWARF CFI, or SFrame alone |
| `cfi-edge`, `cfi-edge-debugframe` | hand-crafted x86-64 CFI edge cases in `.eh_frame` or `.debug_frame`: `.cfi_signal_frame` at function offset 0, `DW_CFA_register` (`%rip` in `%rbx`), nested `DW_CFA_remember_state`/`DW_CFA_restore_state`, `DW_CFA_def_cfa_expression`/`DW_CFA_expression`/`DW_CFA_val_expression`, `DW_CFA_val_offset`/`DW_CFA_val_offset_sf`, `DW_OP_deref_size` widths 3 and 5, `DW_CFA_def_cfa_register` after a CFA expression, 8-deep state stack with 32 explicit register rules, and hot prologue/epilogue transitions |
| `cfi-setloc-debugframe` | PIE executable and `.debug_frame`-only `libsetloc.so` using `DW_CFA_set_loc` with an absolute address past the call site |
| `cfi-sized-aug` | hand-crafted `.eh_frame` CIE whose `'zR'` augmentation length includes two trailing bytes (`DW_CFA_undefined %rbx`) |
| `cfi-pcrel-sleb` | identical frames referencing earlier `.text` with `DW_EH_PE_pcrel \| DW_EH_PE_sleb128` (`0x19`) vs `DW_EH_PE_pcrel \| DW_EH_PE_sdata4` (`0x1b`) |
| `fallback-edge` | CFI-less x86-64 fallback cases: custom `SA_RESTORER` (`nocfi_rt_sigreturn`), prologue/epilogue instruction decoding (`proepi`), lazy-PLT stub (`lazy_plt`), and `[vsyscall]` (`vsyscall`) |
| `cfi-bridge-{control,fp,frameless}` | one executable with full CFI, or a gap at the bridge with or without a frame pointer |
| `cfi-debug-bridge-{eh,both,hole,side}` | `.eh_frame` for `driver`/`leaf` with `bridge` in `.eh_frame`, embedded `.debug_frame`, stripped, or split `.debug` sidecar |
| `dwp-mixed`, `dwp-mixed-loose` | mixed GCC and Clang split-DWARF units packaged into `dwp-mixed.dwp` (loose `.dwo` files removed) vs loose `.dwo` control |
| `cfi-realign`, `cfi-realign-control` | register saves after and before stack realignment, with caller CFAs based on the saved registers |
| `fp-chain`, `fp-chain-control` | three consecutive frame-pointer steps followed by an `%rsp`-based DWARF rule |
| `fp-stride-{limit,over,control}` | frame-pointer fallback at 16 KiB and 16 bytes beyond it, with a matching full-CFI control |
| `cfi-register-{swap,stack}` | two live CFA registers recovered from each other or from separate stack slots |
| `namespace-hops` | four calls through two live instances of the same DSO, checked against each instance's address range |
| `ffi-callback` | outbound libffi call and closure using either the Microsoft x64 or System V AMD64 ABI, requires libffi development headers |
| `fde-overlap` | two FDEs at the same start address with different lengths and an index pointing to the shorter record |
| `fde-nested`, `fde-nested-control` | three hot loops in one frame, with or without a second indexed FDE covering the middle loop |
| `exec-replace-{before,after}`, `exec-replace-nohdr-{before,after}` | indexed and `--no-eh-frame-hdr` PIE workloads that `execv()` into a second image under the same TID (leader or `--worker` pthread) |
| `exec-self` | PIE that maps `/proc/self/exe` at `0x10000000` before `execl()`ing itself (`--direct` control) and prints exact caller addresses |
| `clone-after` | non-PIE `clone` syscall wrapper with `%rax`-dependent `DW_CFA_val_expression` return-address rule shared by parent and child |
| `second-rx-{segment,control}` | non-PIE workload with its hot leaf in a second distant RX `PT_LOAD` segment vs contiguous text control |
| `cache-stress` | generated workload calling 300 distinct functions in round-robin order (`tools/gen_cache_stress.py`) to exceed 128-slot CFI caches |
| `cfi-cycle` | robustness/negative CFI cases: self-referential CFA/RA cycle, unmapped return address, and FDE with no CFA rule (`missing_cfa`) |
| `dynamic-corner` | anonymous `mmap` JIT stubs (with and without FP), unlinked `(deleted)` `dlopen` DSO, `dlmopen(LM_ID_NEWLM)`, two simultaneously mapped copies of `libplugin.so`, and the `newline_dso` and `plain_dso` filename cases |
| `splitstack-gcc`, `splitstack-gcc-control` | recursion with segmented or contiguous stacks, with a count of stack address discontinuities |
| `icf-clang-{control,gold,lld,mold}` | two callers of `spin()` with distinct addresses in the control and identical code folding in the linker variants |
| `eh-hdr-{control,unsorted,short,long,version,pcrel,datarel,tombstone}` | non-PIE `mixed_cfi` program with an intact `.eh_frame_hdr` table, or patched to be unsorted, omit the last FDE, claim entries past its end, set version 2, re-encode entries as `pcrel` or `eh_frame_ptr` as `datarel`, or replace the last entry with a `(i32::MAX, 0)` tombstone |
| `eh-tombstone-{control,far}` | non-PIE `mixed_cfi` program with a CFI-less frame-pointer `bridge` mapped past `hdr_va + 0x7fffffff` and a trailing `tombstone_pad` FDE patched to `(i32::MAX, 0)` |
| `eh-mold-empty-fde` | mold-linked `mixed_cfi` program with zero-length cold FDEs emitting trailing `(i32::MAX, 0)` entries in `.eh_frame_hdr` and a 32-byte `--build-id=fast` note |
| `libgcc-unwind` | samples inside libgcc's `_Unwind_Backtrace` and in the phase 1 search of `_Unwind_RaiseException` |
| `ifunc-lazy` | GNU IFUNC resolver run by the dynamic loader's lazy binding trampoline or, as the control, inside `dlopen(RTLD_NOW)` |

### musl and glibc

Build the same C workload and shared library against both libcs. The
optional `c-musl-O2` variant requires `musl-gcc` by default. Set `MUSL_CC`
to select a compatible compiler.

```sh
make bin/c-gcc-O2 bin/c-musl-O2
SCENARIO=c_signal tools/run.sh c-gcc-O2 c-musl-O2
SCENARIO=c_pthread tools/run.sh c-gcc-O2 c-musl-O2
SCENARIO=c_pthreads tools/run.sh c-gcc-O2
```

The signal report counts samples unwound from the handler back into
`scenario_signal` and `main`. The pthread report counts recovery of
`thread_fn`. `c_pthreads` starts four concurrent workers and requires
samples in `spin` from at least two TIDs, with every sample reaching
`thread_fn` in both unwinders. These reports show how often each unwinder reaches a
recognized stack root. Landmark counts use the sampled
instruction pointer even when an unwinder returns an empty chain.

### Reordered and split functions

`make check-bolt` links the x86-64 C workload and its shared library with
`--emit-relocs` and rewrites both with LLVM BOLT (override `LLVM_BOLT` for
a versioned executable). The executable uses `src/c/bolt_order.txt` and
`--split-strategy=all` so no profile is needed. The check verifies the
function order and unwind coverage, including every cold fragment of
`spin`, then runs the program. Record it with `tools/run.sh c-gcc-O2-bolt`.
Samples in the loop can resolve to a name such as `spin.cold.1`.

### UPX-packed static executable

`make check-upx` packs a copy of `c-gcc-O2-static` with UPX (`upx-ucl` on
Ubuntu), checks its integrity with `upx -t`, and runs one round. The packed
binary is excluded from the default build and automatic program selection.
Some endpoint security software quarantines packed executables.

```sh
make check-upx
tools/run.sh c-gcc-O2-static c-gcc-O2-static-upx
```

UPX unpacks the workload into anonymous memory. Check the mean depths
alongside agreement. Both unwinders can return empty chains for the same
samples, yielding 100% agreement with a mean depth of zero.

## x86-64 unwinding cases

The cases in this section are x86-64 programs. Build each with
`make bin/<program>` and record one case with
`SCENARIO=<scenario> tools/run.sh <program>`. Each section says what the
scenario report checks.

### CFI, FDE and object layout cases

The register, namespace, and libffi cases each have a positive control.
Run each check separately.

```sh
SCENARIO=reg_swap tools/run.sh cfi-register-stack cfi-register-swap
SCENARIO=namespace_single tools/run.sh namespace-hops
SCENARIO=namespace_hops tools/run.sh namespace-hops
SCENARIO=ffi_sysv tools/run.sh ffi-callback
SCENARIO=ffi_win64 tools/run.sh ffi-callback
```

The namespace runner saves the workload's mapping addresses and phase times
in a `.phases` file next to the recording. Keep both files for
`NORECORD=1` replay. The callback check requires the host frame between the
handler and `matrix_outer`. Each scenario exits nonzero if either backend
misses an expected chain. The namespace and callback programs use fixed
workloads. Additional controls and seven standalone cases have their own
recording and replay instructions. [Experiment guide](experiments/README.md)

Record one scenario with `SCENARIO=signal_entry`, `reg_ra`, `val_offset`,
`deref_size`, `def_cfa_after_expr`, or `deep_state`.
The runner accepts `cfi-edge` and `cfi-edge-debugframe` and saves the recording
as `data/<program>.<scenario>.data`. Each backend must recover the expected
sequence from `spin` through `main` in every sample in `spin`. A mismatch
or a recording with zero qualifying samples makes the check exit nonzero.
The checker counts samples using their recorded instruction pointers.
During the call to `spin` in `reg_ra`, the stack return-address slot is
cleared. Recovering `main` requires the return address held in `%rbx`.

```sh
make bin/cfi-edge bin/cfi-setloc-debugframe bin/cfi-sized-aug bin/fallback-edge
SCENARIO=signal_entry tools/run.sh cfi-edge
SCENARIO=val_offset tools/run.sh cfi-edge
SCENARIO=setloc_debugframe tools/run.sh cfi-setloc-debugframe
SCENARIO=sized_aug tools/run.sh cfi-sized-aug
SCENARIO=sa_restorer tools/run.sh fallback-edge
SCENARIO=proepi tools/run.sh fallback-edge
SCENARIO=lazy_plt tools/run.sh fallback-edge
SCENARIO=vsyscall tools/run.sh fallback-edge
```

The runner uses execute breakpoints for `proepi` and `lazy_plt`. It runs
eight rounds and defaults to `STACK=4096` so the burst of hits fits in
the recording buffer. Both checks require eight samples per breakpoint
in the recording and both replays. For `proepi` the report shows caller
recovery separately at `nocfi_pro_mid`, `nocfi_epi_add` and
`nocfi_epi_pop`, but that recovery is report-only and does not fail the
run: neither backend currently recovers the caller at those sites, so
the failing gate for `proepi` is the exact breakpoint hit count. For
`lazy_plt` every sample must unwind from
`nocfi_lazy_plt_stub` through `call_with_zero_rbp` and
`scenario_lazy_plt` to `main`.

#### DSO filenames and anonymous trampolines

```sh
make bin/dynamic-corner
SCENARIO=plain_dso tools/run.sh dynamic-corner
SCENARIO=newline_dso tools/run.sh dynamic-corner
SCENARIO=jit_fp tools/run.sh dynamic-corner
SCENARIO=jit_nofp tools/run.sh dynamic-corner
```

`plain_dso` and `newline_dso` require `spin -> dl_cb -> plugin_run ->
scenario_newline_dso -> main` in order. The same plugin has a plain
filename in `plain_dso` and a space and newline in its name in
`newline_dso`. The latter splits the frame across two lines of
`perf script` output. Each recording keeps its own copy in a directory
under `DATA`. Leave it at the recorded path for replay with `NORECORD=1`.

`jit_fp` and `jit_nofp` call `spin` through an anonymous `mmap`
trampoline, with or without a frame pointer. `jit_fp` requires
recovering the anonymous trampoline frame (`[unknown]`), `scenario_jit_fp`
and `main` after `spin`; `jit_nofp` requires keeping the anonymous
trampoline frame after `spin`.

#### Post-`exec`, second RX segment, stale build-IDs, and `_start` entry

```sh
make bin/exec-replace-before bin/exec-replace-after bin/exec-replace-nohdr-before bin/exec-replace-nohdr-after bin/exec-self
SCENARIO=exec_after tools/run.sh exec-replace-before exec-replace-nohdr-before
tools/run-exec-self.sh
tools/run-exec-self.sh --direct

make bin/second-rx-segment bin/second-rx-control bin/noncontig-dso bin/dso-reuse bin/cache-stress
SCENARIO=second_rx tools/run.sh second-rx-control second-rx-segment
SCENARIO=noncontig_dso tools/run.sh noncontig-dso
SCENARIO=dso_reuse tools/run.sh dso-reuse
SCENARIO=cache_stress tools/run.sh cache-stress

tools/run-stale-buildid.sh
make bin/frame-lld-near bin/frame-lld-id32
tools/check_known_buildid.py
tools/run-symfs.sh
tools/run-entry-start.sh
```

`exec-self` maps `/proc/self/exe` at `0x10000000` before `execl()`ing
itself, so a leftover mapping sits below the post-exec PIE regardless of
ASLR ordering. `tools/run-exec-self.sh` checks that both unwinders recover
`exec_leaf -> exec_caller -> main` with the exact caller addresses printed
by the workload. Pass `--direct` to run without the pre-exec mapping as a
control.

`noncontig-dso` places `noncontig_far_leaf` in a second executable `PT_LOAD`
segment of `libnoncontig.so` at `vaddr = 0x200000` (with a smaller file
offset), maps an anonymous page into the virtual gap between the two
segments, and calls `main -> noncontig_outer -> noncontig_cb ->
noncontig_far_leaf`. This tests module load-bias handling when a shared
library has non-contiguous executable segments with `p_vaddr != p_offset`.

`dso-reuse` `dlopen()`s `libreuse-a.so` (small 32-byte frame in
`reuse_entry_a`), `dlclose()`s it, and `dlopen()`s `libreuse-b.so` (large
256-byte frame in `reuse_entry_b`) at the same virtual base address. This
tests whether an unwinder invalidates cached ELF/DWARF modules when a
different shared library replaces an unloaded one at the same base address.

`run-stale-buildid.sh` builds two versions of a stripped workload whose
build IDs differ but whose workload functions keep the same addresses and
CFI. It records version A and removes its files. A replay given version
B's files, through `--symfs` or a build-ID cache under A's build IDs,
must name no workload function. Each sample must match the chain from
the corresponding empty symfs or cache, including frame addresses. If
the control has an empty chain, the replay may show the recorded IP
alone as `[unknown]`. The cache holding A's files must recover the
`c_shlib` chain for every sample recorded in `spin` and add callers to
at least one such sample. If that control fails, the script fails and
reports the stale cache as untested for that unwinder.

`tools/check_known_buildid.py` records copies of `frame-lld-near` (20-byte
SHA-1 ID) and `frame-lld-id32` (32-byte ID) without build IDs, including
in the mmap records (pass `--binary` to override). It injects each ID
once from disk and once with `perf inject --known-build-ids`. Only the
full build ID has an entry in the private cache. With the executable
hidden, both outputs must preserve the ID, sample keys and IPs. Both
unwinders must recover `spin -> middle -> _start` for every IP in the
original spin range. Set `PERF` for injection and replay and
`RECORD_PERF` to record with a different binary. The checker verifies
both replay backends before recording. It uses `--all-user` even for an
`EVENT` override and defaults
to `cpu-clock:u`. Set `KEEP_DATA=1` to retain the recordings and private
cache under `DATA` (default `data`) after the check.

`run-symfs.sh` records unstripped `.eh_frame` and `.debug_frame`-only
`c_shlib` workloads, removes the live files, and replays each recording
against a fresh empty build-ID cache with hierarchical `--symfs DIR` and
`--symfs DIR,flat`. It fails when `perf script` does not advertise
`,flat`; set `SKIP_FLAT=1` to skip the flat replay explicitly. The `.eh_frame`
variant requires full recovery from both unwinders; the `.debug_frame`
variant requires full recovery from `libdw` and allows `libunwind` to
stop early at `spin`.

`run-entry-start.sh` stops `c-gcc-O2-static` at `_start` and at
`_start+4`, in separate recordings with 256-byte and 65,528-byte stack
dumps. At `_start` the startup CFI still describes a return address at
`[rsp]`, which holds `argc`. From `_start+4` it marks the return address
undefined. The `entry_start` and `entry_start_next` scenarios require
exactly one sample per recording, with only `_start` in the chain. Set
`EXPECT_CURRENT=1` to check the known current behavior instead.

#### Return PC at an FDE boundary

The call to `fde_boundary_leaf` ends exactly where the next frame
description entry (FDE) begins. That entry marks the return address as
undefined. Both unwinders must recover `cfi_fde_boundary` and `main`
using the frame rules at the call site.

```sh
make bin/cfi-edge
SCENARIO=fde_boundary tools/run.sh cfi-edge
```

#### Zero-sized function aliases

The global `spin` and weak `weak_spin` start at the same address. Both
have size zero in `alias-zero`. The control gives both their actual size.
The checker selects samples by the fixed address range up to `_start`
and requires `spin -> middle -> _start` from both unwinders. If
`perf script` supports `--lazy-load-symbols`, the checker also requires
identical samples, addresses and names with lazy loading.

```sh
make bin/alias-sized bin/alias-zero
SCENARIO=alias_binding tools/run.sh alias-sized alias-zero
```

#### Mixed CFI in one executable

All three variants run `main → outer → bridge → leaf`. Only the bridge
object changes. The control bridge has CFI and a frame pointer. The
`fp` bridge keeps the frame pointer and omits CFI. The `frameless`
bridge omits both. The checker requires both backends to recover every
caller through `main` for every sample in `leaf`. The frameless run is a
negative control. A chain that skips `outer` or `main` makes it exit
nonzero even when both backends reach `_start`.

```sh
make bin/cfi-bridge-control bin/cfi-bridge-fp bin/cfi-bridge-frameless
SCENARIO=mixed_cfi tools/run.sh cfi-bridge-control cfi-bridge-fp
SCENARIO=mixed_cfi tools/run.sh cfi-bridge-frameless
```

#### Callee-saved registers after stack realignment

`cfi-realign` models the register saves in vector math wrappers using
scalar instructions. Each wrapper rounds the stack pointer down to a
32- or 64-byte boundary, reserves one block of that size, saves `%rbx`
and `%r14`, then clears both registers. Two `DW_CFA_expression` rules
locate the slots relative to the aligned value of `%rbp`. The control
saves both registers at fixed offsets before realigning the stack.

Each wrapper runs with two incoming alignments. The 32-byte caller uses
the restored `%rbx` for its CFA and the 64-byte caller uses `%r14`.
Both unwinders must recover `spin_32 -> wrapper_32 -> caller_32 ->
bridge -> outer -> main` and the corresponding `_64` chain.

```sh
make bin/cfi-realign bin/cfi-realign-control
SCENARIO=realign_regs tools/run.sh cfi-realign-control cfi-realign
```

#### Consecutive frame-pointer steps

`fp-chain` omits CFI in three consecutive functions. Both unwinders must
recover `leaf -> fp_third -> fp_second -> fp_first -> bridge -> outer -> main`.
The call in `bridge` has a CFA of `%rsp + 32`. The last fallback step
must restore `%rsp` to the address just above the saved return address.
The word there is zero, so dereferencing it loses the caller. The control
adds CFI to all three frames with identical machine code.

```sh
make bin/fp-chain bin/fp-chain-control
SCENARIO=fp_chain tools/run.sh fp-chain-control fp-chain
```

#### Frame-pointer fallback at 16 KiB

These programs use the same `mixed_cfi` check. After unwinding `leaf`,
the distance from the stack pointer in `bridge` to the saved value of
`outer`'s frame pointer is 16,384 bytes in `limit` and 16,400 bytes in
`over`. Both omit CFI for `bridge`. The control restores CFI at 16,400
bytes. The bridge checks the distance at runtime and touches the whole
allocation so perf can copy it. Use the default 65,528-byte stack dump.

```sh
make bin/fp-stride-limit bin/fp-stride-over bin/fp-stride-control
SCENARIO=mixed_cfi tools/run.sh fp-stride-limit fp-stride-control
SCENARIO=mixed_cfi tools/run.sh fp-stride-over
```

The x86-64 libunwind frame-pointer heuristic accepts up to 16 KiB.
Expect a nonzero exit if either backend stops at `bridge` in the
over-limit run. The two other runs should reach `outer` and `main`.

#### Two FDEs with the same start address

The two records agree on the unwind rules throughout their shared
prefix. lld indexes the shorter record in `.eh_frame_hdr`. The first
hot loop lies in both records. The second lies only in the longer
record in `.eh_frame`. Each loop runs in the same physical frame and
must unwind directly to `outer` and then `main`. The checker reports
the loops separately and requires samples in both.

```sh
make bin/fde-overlap
SCENARIO=fde_overlap tools/run.sh fde-overlap
```

#### Nested FDEs with distinct start addresses

One FDE covers three consecutive loops in the same frame. The nested
build adds an indexed FDE for just the middle loop, with identical
unwind rules. For a sample in `fde_tail`, the closest preceding index
entry points to the expired inner record. The outer record still covers
the sample. The control keeps the same loops with only the outer record.

```sh
make bin/fde-nested-control bin/fde-nested \
    bin/fde-nested-nohdr-inner bin/fde-nested-nohdr-outer
SCENARIO=fde_nested tools/run.sh fde-nested-control fde-nested
SCENARIO=fde_nested_tail tools/run.sh fde-nested-control fde-nested
SCENARIO=fde_nested_tail tools/run.sh fde-nested-nohdr-inner fde-nested-nohdr-outer
```

The checker requires samples in `fde_prefix`, `fde_inner` and `fde_tail`.
Each must unwind directly to `outer` and then `main`. Skipping these
callers fails the check even if the unwinder reaches `_start`.

`SCENARIO=fde_nested_tail` jumps straight into `fde_tail`, leaving the
unwinder's FDE cache cold instead of warming it with `fde_prefix` first,
so the result must not depend on which FDE was looked up before.
Replaying the samples alone with `perf script --time` does the same.
`fde-nested-nohdr-inner` and `fde-nested-nohdr-outer` omit
`.eh_frame_hdr` with identical code and swapped FDE order in `.eh_frame`,
exposing linear-scan order sensitivity.

#### `.eh_frame_hdr` and CFI container edges

These fixtures use `SCENARIO=mixed_cfi` (`leaf → bridge → outer → main`)
to isolate table-container edge cases found in `libdw` and `libunwind`:

- `eh-split-phdr-control` and `eh-split-phdr-sstrip` link `.eh_frame` at a
  separate `PT_LOAD` segment (`vaddr - offset` differs from `.eh_frame_hdr`).
  Stripping section headers (`sstrip`) forces lookup through `PT_GNU_EH_FRAME`
  where unwinders that assume a shared `PT_LOAD` bias compute the wrong file
  offset. `tools/run.sh` passes the pre-strip address map
  (`build/frame/eh-split-phdr-sstrip.syms.json`), verified against the
  recorded build ID, so `compare.py` can identify the stripped workload frames
  by IP while the unwinders read only the stripped executable.
- `eh-omit-table` patches `.eh_frame_hdr` (`tools/patch_eh_hdr.py`) with
  `DW_EH_PE_omit` (`0xff`) for both FDE count and table encoding, requiring a
  fallback from the header to a linear `.eh_frame` scan.
- `eh-hdr-unsorted`, `eh-hdr-short`, `eh-hdr-long` and `eh-hdr-tombstone`
  patch the search table of `eh-hdr-control` (`tools/patch_eh_hdr.py --mode`).
  `leaf` and `bridge` are the last two table entries. `unsorted` swaps them,
  `short` decrements `fde_count` so that `bridge` is not in the table, `long`
  adds four to `fde_count` so the table claims entries past the end of the
  section, and `tombstone` replaces the last entry with mold's `(i32::MAX, 0)`
  tombstone pointing at `.eh_frame_hdr` byte 0. The `.eh_frame` records are
  intact, so an unwinder can still recover every frame by checking each table
  result against the FDE and scanning `.eh_frame`.
- `eh-tombstone-control` and `eh-tombstone-far` place a CFI-less
  frame-pointer `bridge` past `hdr_va + 0x7fffffff` with a trailing
  `tombstone_pad` FDE overwritten to `(i32::MAX, 0)` in `eh-tombstone-far`,
  so lookup for `bridge` matches the tombstone entry directly.
  `eh-mold-empty-fde` links zero-length cold FDEs with mold to emit the same
  `(i32::MAX, 0)` entries natively.
- `eh-hdr-version`, `eh-hdr-pcrel` and `eh-hdr-datarel` patch only the
  header of `eh-hdr-control`. `version` sets the version byte to 2, which
  an unwinder must not interpret, so it has to scan `.eh_frame` instead.
  `pcrel` re-encodes every table entry as `DW_EH_PE_pcrel | DW_EH_PE_sdata4`
  and `datarel` re-encodes `eh_frame_ptr` as
  `DW_EH_PE_datarel | DW_EH_PE_sdata4`. The LSB allows both encodings, and
  each table still decodes to the control's.
- `fde-zero-range` emits an unindexed `.eh_frame` with a zero-length
  (`start == end`) FDE immediately before the live FDE covering `bridge`.
- `cfi-dwarf64` encodes `bridge`'s CFI only in a 64-bit DWARF v4
  `.debug_frame` CIE/FDE (`0xffffffff` length escape and 64-bit CIE ID).

- `frame-lld-near`, `frame-lld-wide` and `frame-lld-far` share the same
  fixed-length assembly workload (`spin → middle → _start`,
  `SCENARIO=frame_lld`). `frame-lld-near` uses 32-bit `sdata4` table
  entries at `0x401000`. `frame-lld-wide` keeps the same `.text` address
  and widens the table entries to `DW_EH_PE_datarel | DW_EH_PE_sdata8`
  with `tools/patch_eh_hdr.py --mode wide`, isolating 64-bit table
  decoding from the load address. `frame-lld-far` maps `.text` at
  `0x100401000`, so lld emits 64-bit encodings for both `eh_frame_ptr`
  and the table entries. If lld cannot index the distant code, the build
  reserves space for the same index and fills it from the relocated FDEs
  with `tools/patch_eh_hdr.py --mode far`. The offline check compares each
  index entry with the corresponding FDE reported by GNU readelf.

```sh
make bin/eh-split-phdr-control bin/eh-split-phdr-sstrip \
    bin/eh-omit-table bin/fde-zero-range bin/cfi-dwarf64 \
    bin/eh-hdr-control bin/eh-hdr-unsorted bin/eh-hdr-short bin/eh-hdr-long \
    bin/eh-hdr-tombstone bin/eh-tombstone-control bin/eh-tombstone-far \
    bin/eh-hdr-version bin/eh-hdr-pcrel bin/eh-hdr-datarel \
    bin/frame-lld-near bin/frame-lld-id32 bin/frame-lld-wide bin/frame-lld-far
SCENARIO=mixed_cfi tools/run.sh eh-split-phdr-control eh-split-phdr-sstrip eh-omit-table fde-zero-range cfi-dwarf64
SCENARIO=mixed_cfi tools/run.sh eh-hdr-control eh-hdr-unsorted eh-hdr-short eh-hdr-long eh-hdr-tombstone
SCENARIO=mixed_cfi tools/run.sh eh-tombstone-control eh-tombstone-far
SCENARIO=mixed_cfi tools/run.sh eh-hdr-control eh-hdr-version eh-hdr-pcrel eh-hdr-datarel
SCENARIO=frame_lld tools/run.sh frame-lld-near frame-lld-id32 frame-lld-wide frame-lld-far
```

#### Clang CFI (`cfi-jump`)

`cfi-jump` is built with Clang `-fsanitize=cfi` and LLD, which turns the
indirect call in `go` into a type check and a jump through the target's
jump table entry. That producer has emitted nested FDEs and then omitted
the outer record from `.eh_frame_hdr`. `go` spins before each checked
call, and the `cfi_jump` scenario expects `go → main` for samples there.
`make check-more-edges` checks the loop, the checked jump and the FDE
coverage of `go`, and runs the program.

```sh
make bin/cfi-jump
SCENARIO=cfi_jump tools/run.sh cfi-jump
```

#### DWARF expressions, exotic CFA opcodes, and `noreturn` function ends

- `cfi-expr-edge` exercises three hand-crafted CFI cases:
  - `expr_bra`: `DW_CFA_def_cfa_expression` using `DW_OP_bra`, `DW_OP_skip`,
    `DW_OP_rot`, `DW_OP_swap`, `DW_OP_over`, `DW_OP_pick`, and `DW_OP_drop`
    to skip poison bytes and compute the CFA.
  - `expr_addr`: PIE `.debug_frame` `DW_CFA_def_cfa_expression` using
    `DW_OP_addr` + `DW_OP_deref` to read an offset from `.rodata` outside the
    recorded stack dump (testing both PIE load-bias addition and ELF-backed
    memory reads). `cfi-expr-edge-split` moves `.debug_frame` into a
    `.gnu_debuglink` sidecar whose `.rodata` is `NOBITS`, checking that the
    memory read still uses the executable.
  - `cfa_exotic`: `DW_CFA_advance_loc2` (264-byte gap), `DW_CFA_def_cfa_sf`,
    `DW_CFA_def_cfa_offset_sf`, `DW_CFA_GNU_args_size`, and
    `DW_CFA_GNU_negative_offset_extended` recovering the caller's `%rbp` from
    `CFA+8`.
- `cfi-encoding-edge` exercises CIE encodings, `DW_CFA_restore`, and DWARF
  expression evaluator limits:
  - `restore`: `DW_CFA_restore %rbp` before calling `spin`, resetting `%rbp`
    to the compiler CIE's unspecified rule (shown as `u` by `readelf -wF`,
    treated by x86-64 ABI unwinders as `same_value` for `cfi_restore_outer`).
  - `loop_ok`, `skip_end`, `steps_over`: backward-branching CFA expressions
    (40-iteration loop ending at `DW_OP_nop`, `DW_OP_skip` targeting one byte
    past the last opcode, and a 1200-iteration loop of ~6000 steps exceeding
    `libdw`'s `0x1000`-step cap).
  - `stack_mid`, `stack_over`: CFA expressions 70 deep (between
    `libunwind`'s 64-slot and `libdw`'s 256-slot stack limits) and 260 deep
    (above both). `stack_mid` must unwind to `main`. `stack_over` would
    give `rsp + 48` if unbounded. Each backend must keep its samples and
    stop at `spin` or `cfi_expr_stack_over`.
  - `eh_aug`, `zpr_uleb`, `sdata2`, `aligned`: custom `.debug_frame` CIEs for
    legacy non-`z` `"eh"` augmentation, `"zPR"` with `DW_EH_PE_uleb128`
    personality, `DW_EH_PE_sdata2`, and `DW_EH_PE_aligned` starting at
    `4 mod 8` (which GNU `readelf` mis-decodes).
  - `code_align`, `ra_column`, `data_align`: hand-written `.eh_frame` CIEs
    with `code_alignment_factor` 4 (both `advance_loc` deltas scaled),
    `return_address_register` 11 (`%r11`, with no rule for `%rip`), and
    `data_alignment_factor` +8. The last needs negative factored offsets,
    which only `DW_CFA_offset_extended_sf` encodes, scales
    `DW_CFA_def_cfa_offset_sf` by +8, and clears `%rbp` so that
    `cfi_data_align_outer`'s rbp-based CFA depends on the saved slot.
  - `cie_v3`: an `.eh_frame` CIE with version 3, whose return-address
    column is a ULEB128. It is written as the padded two-byte form
    `0x90 0x00` (16), so a reader that takes a single byte gets 144.
  - `extended`: `DW_CFA_offset_extended`, `DW_CFA_restore_extended` and
    `DW_CFA_advance_loc4` in an `.eh_frame` FDE. The CIE has no rule for
    `%rip`, so the return address comes from `DW_CFA_offset_extended`.
    `cfi_extended_inner` clears its saved `%rbp` slot and marks `%rbp`
    restored before calling `spin`, so the rbp-based CFA of
    `cfi_extended_outer` is right only if the restore is applied.
  - `expr_mod`: CFA expression `rsp + ((-4) mod 52) + 36`. `DW_OP_mod` on
    the generic type is unsigned, as in libgcc, and gives `rsp + 48`.
  - `div_zero`, `mod_zero`: invalid CFA expressions dividing by zero with
    `DW_OP_div` and `DW_OP_mod`. Each backend must keep the sample and stop
    after `cfi_expr_div_zero` or `cfi_expr_mod_zero` without trapping.
  - `unaligned_cfa`: copies `%rip` to `1(%rsp)` (zeroing `40(%rsp)`) and
    describes it with `DW_CFA_expression` (`DW_OP_breg7 + 1`), forcing an
    unaligned 8-byte read from the recorded stack dump.
- `cfi-pcrel-sleb` pairs two identical frames referencing earlier `.text`
  from `.eh_frame`: `pcrel_sleb` re-encodes its CIE and FDE as
  `DW_EH_PE_pcrel | DW_EH_PE_sleb128` (`0x19`), while `pcrel_sdata4`
  keeps `DW_EH_PE_pcrel | DW_EH_PE_sdata4` (`0x1b`) as the control.
- `cfi-reg-expr` exercises register/value DWARF expressions and multi-hop
  `DW_CFA_register` chains:
  - `expr_rip`: `DW_CFA_expression` for `%rip` pointing to a relocated return
    address at `0(%rsp)` (while `CFA-8` is zeroed) using `DW_OP_bregx` and
    signed arithmetic/comparison opcodes (`consts`, `abs`, `neg`, `div`, `shra`, `lt`).
  - `val_expr_rip`: `DW_CFA_val_expression` computing `%rip` directly from an
    XOR-encoded stack slot while `CFA-8` is zeroed.
  - `val_expr_reg`: portable DWARF-5 `DW_CFA_val_expression` using
    `DW_OP_breg12(0)` to recover caller `%rbp` (both unwinders recover `main`).
  - `val_expr_reg_opreg`: `DW_CFA_val_expression` using `DW_OP_reg12`, a
    register location operation that DWARF does not allow in a value
    expression, so consumers differ.
  - `reg_chain`: 3-frame `DW_CFA_register` chain (`rbp -> r12 -> r13` and
    `rip -> r14`) while the caller's `r14` is saved at `CFA-24`. The return
    address is the frame's own `r14`, not the saved slot.
- `noreturn-end` compiles a C `__attribute__((noreturn))` call at the very
  last byte of `noreturn_caller` with `-falign-functions=1` so the saved
  return PC lands on byte 0 of the adjacent `dummy_after()` function.

```sh
make bin/cfi-expr-edge bin/cfi-expr-edge-split bin/cfi-encoding-edge bin/cfi-pcrel-sleb bin/cfi-reg-expr bin/noreturn-end
for s in pcrel_sleb pcrel_sdata4; do
    SCENARIO=$s tools/run.sh cfi-pcrel-sleb
done
for s in expr_bra expr_addr cfa_exotic; do SCENARIO=$s tools/run.sh cfi-expr-edge; done
SCENARIO=expr_addr tools/run.sh cfi-expr-edge cfi-expr-edge-split
for s in restore loop_ok skip_end steps_over stack_mid stack_over eh_aug zpr_uleb sdata2 aligned \
        expr_mod div_zero mod_zero code_align ra_column data_align cie_v3 extended unaligned_cfa; do
    SCENARIO=$s tools/run.sh cfi-encoding-edge
done
for s in expr_rip val_expr_rip val_expr_reg val_expr_reg_opreg reg_chain; do
    SCENARIO=$s tools/run.sh cfi-reg-expr
done
SCENARIO=noreturn_end tools/run.sh noreturn-end
```

#### Non-monotonic stack switch without CFI (`fp-altstack`)

`fp-altstack` is built with frame pointers and no CFI (`-g0` + `NOCFI`).
`mid_caller` switches `%rsp` upward to `high_bridge`, which switches `%rsp`
downward to `alt_spin` so a single large stack dump (use the default
`STACK=65528` in `tools/run.sh`, or `--stack-bytes 65536` with
`bin/dwflst-sample`) contains all three frames while unwinding back to
`mid_caller` sees `fp < sp`. `fp-altstack-control` keeps the same stack
switches with full CFI.

```sh
make bin/fp-altstack bin/fp-altstack-control
SCENARIO=fp_altstack tools/run.sh fp-altstack-control fp-altstack
```

#### Nested `sigaltstack` signals, `swapcontext` and `siglongjmp` (`sig-nested`)

- `sig_nested`: `sig_nested_outer` raises `SIGUSR1` into `sig_handler_a`,
  which installs a 16 KiB `sigaltstack` on its own stack frame and triggers
  `SIGUSR2` (`SA_ONSTACK`) via an inline `kill` syscall into `sig_handler_b`
  and `sig_nested_spin`. With the default `STACK=65528`, both nested
  `rt_sigreturn` frames and the interrupted main-stack callers sit in one
  stack dump.
- `swapcontext`: `ctx_outer` switches via `makecontext`/`swapcontext` onto a
  16 KiB user stack running `ctx_entry -> ctx_spin`.
- `siglongjmp`: `run_siglongjmp` holds a `sigsetjmp` on the main stack and
  raises `SIGUSR1` into an `SA_ONSTACK` handler on a 16 KiB `sigaltstack`
  that `siglongjmp`s back, after which `run_siglongjmp` calls `jmp_spin`.
  Samples in the leaf must show `jmp_spin`, `run_siglongjmp` and `main`,
  without the abandoned handler or trigger frames. `siglongjmp_same` is
  the same shape with the jump taken from a helper on the same stack
  instead of the handler.

```sh
make bin/sig-nested
SCENARIO=sig_nested tools/run.sh sig-nested
SCENARIO=swapcontext tools/run.sh sig-nested
SCENARIO=siglongjmp tools/run.sh sig-nested
SCENARIO=siglongjmp_same tools/run.sh sig-nested
```

#### Deep C++ inline expansion (`inlines-cpp`) and `libdwfl` unwind sources

- `inlines-cpp` nests four `always_inline` functions (`inline_lv1`..`inline_lv4`)
  inside `inline_outer`, calling non-inlined `inline_leaf`, to test caller
  (`pc - 1`) inline frame expansion across unwinders (`SCENARIO=cpp_inlines`).
- `dwp-mixed` packages a GCC split-DWARF unit (which emits
  `.debug_line.dwo`) with a Clang split-DWARF unit and header (which do
  not) into `bin/dwp-mixed.dwp` and removes the loose `.dwo` files.
  `dwp-mixed-loose` keeps the loose `.dwo` files as the control.
  `tools/run-dwp-mixed.sh` records both with an isolated empty build-ID
  directory and runs `tools/check_dwp.py` to compare inline source files
  and line numbers across `addr2line.style` backends (`libdw`, `llvm`,
  `addr2line`; set `STYLES=llvm` to check one backend).
- `make bin/dwfl-sources` (requires `libdw` >= 0.193) builds a small helper
  that uses `dwfl_frame_unwound_source()` to print whether `libdwfl` produced
  each frame from `[eh_frame]`, `[dwarf]`, or `[ebl]` frame-pointer fallback.
- `make bin/dwflst-sample` (requires `libdw` >= 0.194 on x86-64) captures a
  live register + stack snapshot from a child process's leader thread (and
  warns to `stderr` if the process is multithreaded) and unwinds it directly
  through `dwflst_sample_getframes()`. `--boundary-check` places a truncated
  stack snapshot flush against a `PROT_NONE` guard page so a saved return
  address straddles `stack_size`, testing whether `sample_memory_read()` bounds
  its 8-byte word read (pass `--strict` to exit nonzero on `SIGSEGV`).
  `check-dwfl-sources`, `check-dwflst-sample`, and `check-dwflst-boundary` are
  manual/optional targets requiring `libdw-dev` (not run in GitHub Actions CI):

```sh
make bin/inlines-cpp bin/dwp-mixed bin/dwp-mixed-loose
SCENARIO=cpp_inlines tools/run.sh inlines-cpp
SCENARIO=dwp_mixed tools/run.sh dwp-mixed dwp-mixed-loose
tools/run-dwp-mixed.sh

make check-dwfl-sources check-dwflst-sample
make check-dwflst-boundary   # strict: fails with OOB-READ on unpatched elfutils
bin/dwfl-sources --delay-ms 30 -- bin/cfi-bridge-fp 50
bin/dwfl-sources --delay-ms 30 -- bin/cfi-debug-bridge-both 50
bin/dwflst-sample --delay-ms 30 --boundary-check --strict -- bin/cfi-bridge-control 50
```

- `compact-mold-{control,compact,split,compact-split}` links mixed DWARF 4
  and DWARF 5 units with dead functions under mold `--gc-sections`, with
  and without `--compact-debug` and `--separate-debug-file`.
  `make check-mold` is a manual/optional target (requiring `mold` >= 3.1
  for `--compact-debug`, not run in GitHub Actions CI) that checks
  `.gnu_debuglink` CRC32, `NOBITS` placeholders,
  removed dead DIEs, DWARF line compaction (`DW_LNS_advance_pc` from 0),
  and `llvm-symbolizer` equivalence, alongside `uprobe-workload-mold`,
  `c-gcc-O2-xonly-mold`, and `eh-mold-empty-fde`.
  `tools/run-compact-debug.sh` records all four variants with an isolated
  empty build-ID directory and runs `tools/check_compact_debug.py` to
  check non-inline unwind parity and compare all seven inline callers and
  source lines (`SCENARIO=compact_debug`) across `addr2line.style`
  backends (`libdw`, `llvm`, `addr2line`).

```sh
make check-mold
SCENARIO=compact_debug tools/run.sh compact-mold-control compact-mold-compact compact-mold-split compact-mold-compact-split
tools/run-compact-debug.sh
SCENARIO=c_shlib tools/run.sh c-gcc-O2-xonly-mold
SCENARIO=mixed_cfi tools/run.sh eh-mold-empty-fde
```

#### Return address at the stack-dump limit

The hot loop keeps its return address at bytes 4088 through 4095 of the
recorded stack. The first run requires both unwinders to stop at the leaf.
The next two require both to recover `cfi_stack_dump`, including when the
saved address occupies the last eight bytes of the dump.

```sh
STACK=4088 SCENARIO=stack_dump_short tools/run.sh cfi-edge
STACK=4096 TAG=4096 SCENARIO=stack_dump tools/run.sh cfi-edge
STACK=4104 TAG=4104 SCENARIO=stack_dump tools/run.sh cfi-edge
```

### Outermost frames, rseq, and TLSDESC

```sh
make check-host-edges
SCENARIO=outermost tools/run.sh outermost
SCENARIO=rseq_abort tools/run.sh rseq-abort
SCENARIO=tlsdesc tools/run.sh tlsdesc
make bin/clone-after
tools/run-clone-after.sh
```

- `outermost` expects exactly `spin → context_fn → start_context`. `start_context` marks `%rip` undefined, the same marker glibc and musl put on `_start`, `clone`, and `__start_context`. A further frame is a failed chain.
- `clone-after` sets an execute breakpoint at `cfi_clone_shared` immediately after `syscall` in `cfi_clone_after` and uses a `DW_CFA_val_expression` that checks `%rax`. Every parent sample must recover `cfi_clone_after -> clone_caller -> main`, and every child sample must stop after the single `cfi_clone_after` frame without reading the non-zero word on the child stack.
- `rseq_abort` expects `spin → rseq_abort → main`. The kernel restarts a critical section at `rseq_abort`, whose preceding word is the rseq signature. A restart can show that pc with the critical section's registers.
- `tlsdesc` expects `spin → tls_touch → main`. The access uses `-mtls-dialect=gnu2`, so a sample can also land in the loader's TLSDESC stub between `tls_touch` and `main`.

### Coroutine resumed on a worker thread

The main thread runs a C++20 coroutine up to its suspension point and
hands it to a worker. Samples in the post-resume `spin` call must reach
`coro_resume` and the worker's `coro_thread` entry in both unwinders.

```sh
make bin/cpp-gcc-O2 bin/cpp-clang-O2
SCENARIO=coroutine_migrate tools/run.sh cpp-gcc-O2 cpp-clang-O2
```

### Code without a backing file

`make bin/nofile` builds a program whose callers run from memory that perf
cannot read after the recording. The sampled `nofile_spin` is in the
file-backed `libnofile.so`, so every sample has a known leaf.

| Scenario | Callers of `nofile_spin` |
|---|---|
| `nofile_file` | program text mapped from the file (control) |
| `nofile_remap_mremap` | the program text replaced with an anonymous copy by `mremap()` |
| `nofile_remap_fixed` | the program text replaced with an anonymous copy by `mmap(MAP_FIXED)` |
| `nofile_memfd_dso` | a function in a library `dlopen()`ed from a memfd |
| `nofile_memfd_exec` | a child that `fexecve()`s a memfd copy of the program |
| `nofile_memfd_exec_newid` | the same with a changed GNU build ID in the copy |

```sh
make bin/nofile
SCENARIO=nofile_remap_fixed tools/run.sh nofile
```

Programs that move their text to huge pages do the same as the remapping
cases. The kernel does not report `mremap()` to perf, so perf keeps
the file mapping for that range. A memfd copy of a program on disk has
the same build ID as the file, which perf can use. The
`nofile_memfd_exec_newid` case leaves perf without a file. Without a
scenario argument, each case runs all its rounds in turn. The
remapping cases run last.

### Starting programs through the dynamic loader

With `LOADER=1`, `run.sh` starts each program through the loader named by
its `PT_INTERP` header, as in `/lib64/ld-linux-x86-64.so.2 bin/c-gcc-O2`.
The kernel then maps only the loader, and the loader maps the program
like a shared library. This includes non-PIE programs, which the loader
maps at their link-time address. The recordings are saved as
`data/<program>.ldso.data`. Static programs are skipped.

```sh
LOADER=1 tools/run.sh c-gcc-O2 c-gcc-O2-nopie corner-gcc-O2
```

The `corner` fork-and-exec case detects the loader start (`AT_BASE` is 0)
and starts its child through the loader too.

### pthread cancellation and C++ exceptions

`make bin/pthread-cancel` builds a C++ workload that runs the same RAII
destructor from two kinds of unwinding. In the cancel case, a thread
blocked in `read()` is cancelled and glibc's forced unwind runs the
destructor. In the throw case, a C++ exception runs it.

```sh
make bin/pthread-cancel
SCENARIO=pthread_cancel tools/run.sh pthread-cancel
SCENARIO=pthread_throw tools/run.sh pthread-cancel
```

For samples in `cancel_spin`, the report counts recovery of
`CancelGuard::~CancelGuard` and of the thread function past the
unwinder's landing pad.

### Lazy binding through an audit module

`make bin/audit-plt` builds a program that calls `audit_target()` in a
shared library through the PLT, plus the glibc audit module
`libaudit-plt.so`. With lazy binding, every call goes through the dynamic
loader's profiling trampoline (`_dl_runtime_profile`), and the module's
`la_x86_64_gnu_pltenter` hook spins before the target is called. With
`LD_BIND_NOW=1`, the same call reaches `audit_target()` directly. The
runner loads the module with `LD_AUDIT` and sets `LD_BIND_NOW` for
`audit_eager`. The audit hook is x86-64 specific.

```sh
make bin/audit-plt
SCENARIO=audit_lazy tools/run.sh audit-plt
SCENARIO=audit_eager tools/run.sh audit-plt
```

### IFUNC resolvers under the dynamic loader

`make bin/ifunc-lazy` builds a program that `dlopen()`s
`libifunc-user.so` in each round, calls it and `dlclose()`s it again. The
library calls `ifunc_target`, a GNU indirect function in
`libifunc-impl.so` whose resolver spins. In `ifunc_lazy` the library is
opened with `RTLD_LAZY` and linked with `-z lazy`, so the first call jumps
from the PLT into the loader's lazy binding trampoline
(`_dl_runtime_resolve_*`), which realigns the stack to save the vector
registers before `_dl_fixup` runs the resolver. In the `ifunc_eager`
control, `RTLD_NOW` runs the resolver during `dlopen()`. The runner unsets
`LD_BIND_NOW`.

```sh
make bin/ifunc-lazy
SCENARIO=ifunc_lazy tools/run.sh ifunc-lazy
SCENARIO=ifunc_eager tools/run.sh ifunc-lazy
```

For samples in `ifunc_spin`, the report counts recovery of the resolver
(named `ifunc_target`, the IFUNC symbol whose value is the resolver's
address, or `ifunc_resolver` when perf expands inline frames from debug
info), `ifunc_user_entry` past the loader frames in the lazy case,
`ifunc_round` and `main`.

### Inside libgcc's unwinder

`make bin/libgcc-unwind` builds a program that spins in callbacks from
libgcc's own unwinder in `libgcc_s.so.1`. In `unwind_backtrace`,
`_Unwind_Backtrace` calls the trace callback. In `unwind_search`, an
assembly frame whose `"zPR"` CIE names a C personality routine lies between
the caller and `_Unwind_RaiseException`. The phase 1 search calls the
routine, which spins and continues the search. No frame handles the
exception, so `_Unwind_RaiseException` returns to its caller.

```sh
make bin/libgcc-unwind
SCENARIO=unwind_backtrace tools/run.sh libgcc-unwind
SCENARIO=unwind_search tools/run.sh libgcc-unwind
```

Both scenarios require every caller from `spin` through the libgcc frame to
`main`.

### Non-zero load base

`c-gcc-O2-base-exe` and `c-gcc-O2-base-dso` run the C workload with the
program or `libwork` linked at a non-zero base, so the load bias differs
from the mapping start. GNU ld turns a PIE with a non-zero text segment
into `ET_EXEC`, so the program is linked with lld, and `c-gcc-O2-lld` is
its control. `c-gcc-O2` is the control for the library.

```sh
make bin/c-gcc-O2 bin/c-gcc-O2-lld bin/c-gcc-O2-base-exe bin/c-gcc-O2-base-dso
SCENARIO=c_shlib tools/run.sh c-gcc-O2-lld c-gcc-O2-base-exe
SCENARIO=c_shlib tools/run.sh c-gcc-O2 c-gcc-O2-base-dso
```

### Plugin constructor and destructor

The plugin has separate hot loops in its constructor and destructor.
Both unwinders must trace constructor samples through the loader to
`plugin_load` and destructor samples to `plugin_unload`.

```sh
make bin/plugin-lifecycle
SCENARIO=plugin_lifecycle tools/run.sh plugin-lifecycle
```

### Precise sampling

`make bin/skid` builds a loop that calls a leaf function with a 4 KiB
frame every few cycles. The stack pointer moves by more than 4 KiB at
each call and return. A precise event reports the IP of the sampled
instruction. If the captured user registers and stack come from the later
interrupt instead, the unwinder applies the CFA rule for the sampled
instruction to a stack pointer from another function. Record the same
program with an ordinary and a precise event and compare the reports.
`TAG` keeps both recordings:

```sh
make bin/skid
SCENARIO=skid tools/run.sh skid
SCENARIO=skid EVENT=cycles:pp TAG=pp tools/run.sh skid
```

On AMD, `cycles:pp` uses IBS, which cannot exclude the kernel, so leave
out `:u`. Use `cycles:upp` for PEBS on Intel. The scenario report counts
recovery of the callers for samples in `skid_leaf` and in `skid_loop`.

### Faults at a function's first instruction

`make bin/fault-entry` builds an x86-64 program whose target functions
fault at their first instruction. The signal handler spins and then
resumes the target. The interrupted frame's IP is the function's entry
address. An unwinder must look up that frame's CFI at the IP itself
because the frame above it is a signal frame. Each target directly follows
a neighbor whose last instruction runs with a 4 KiB frame, so a lookup at
IP - 1 reports the neighbor and reads the return address from the wrong
slot.

```sh
make bin/fault-entry
SCENARIO=fault_ill tools/run.sh fault-entry
SCENARIO=fault_segv tools/run.sh fault-entry
SCENARIO=fault_trap tools/run.sh fault-entry
```

`fault_ill` executes `ud2` and `fault_segv` loads from address 0. The
`fault_trap` control executes `int3`, after which the kernel reports the
address of the following instruction. For samples in `fault_spin`, the
report counts recovery of the handler, the target, its caller, and
`main`.

### uprobes and uretprobes

`uprobe-workload` (GNU ld), `uprobe-workload-lld`, and
`uprobe-workload-mold` are PIEs with a 20 KiB read-only segment. GNU ld
maps `.text` with zero `p_vaddr - p_offset` bias, whereas lld and mold
shift the executable segment by a page boundary. `tools/check_uprobe_offset.py`
checks the segment bias, verifies the 10-byte NOP lies at the biased file
offset (and not at the raw `st_value`), and compares unprivileged
`perf probe -D` definitions against the expected file offsets.

`tools/run-uprobe.sh` accepts optional program names (defaulting to
`uprobe-workload`, plus `uprobe-workload-lld` and `uprobe-workload-mold`
when built), runs `tools/check_uprobe_offset.py` when both the control
and a biased PIE are selected, attaches uprobes with `perf probe` (which
needs root), records two scenarios, verifies probe event counts and
symbols with `tools/check_uprobe_events.py` (`ROUNDS` return events on
`uprobe_outer` for `uretprobe`, and `20 * ROUNDS` entry events on
`uprobe_target` for `uprobe_entry`), and removes the probes again.
`PROBE_PERF` selects the perf command used for the probes, for example
`PROBE_PERF="sudo $PERF"`.

- `uretprobe` samples `cycles:u` while a uretprobe on `uprobe_mid` is
  pending. The kernel has replaced `uprobe_mid`'s return address on the
  stack with the address of the `[uprobes]` trampoline, and the original
  is kept only in the kernel. The scenario expects
  `spin → uprobe_mid → uprobe_outer → main`.
- `uprobe_entry` samples the uprobe itself. `uprobe_target` starts with the
  10-byte NOP `66 2e 0f 1f 84 00 00 00 00 00`, which x86-64 kernels with
  optimized uprobes rewrite into a call to the trampoline after the first
  hit. The scenario expects `uprobe_target → uprobe_loop → main`.

```sh
make bin/uprobe-workload bin/uprobe-workload-lld bin/uprobe-workload-mold
python3 tools/check_uprobe_offset.py --perf "$PERF" \
    bin/uprobe-workload bin/uprobe-workload-lld bin/uprobe-workload-mold
PROBE_PERF="sudo $PERF" tools/run-uprobe.sh
```

`make check-cases` checks the NOP, entry CFI row, calls and segment bias
for `uprobe-workload` and `uprobe-workload-lld`, and runs both scenarios
without probes. `make check-mold` repeats those checks for
`uprobe-workload-mold`.

### APX registers and CET shadow stacks

`apx-edge` uses the APX register `%r16` (DWARF 130) in its CFI. Upstream
perf can sample `%r16`–`%r31` with the other user registers. `apx_ra`
keeps the return address only in `%r16` (`DW_CFA_register rip, r130`)
and clears its stack slot while `spin` runs. `apx_cfa` defines the CFA
as `%r16` while `%rsp` is aligned down and `%rbp` is cleared. `%r16` is
caller-saved, so `spin` states that it keeps it (`DW_CFA_same_value`).
The program exits with status 77 unless the CPU and kernel enable APX.

`shstk-edge` is built with `-fcf-protection=full`, so glibc enables the
CET shadow stack when the program runs with
`GLIBC_TUNABLES=glibc.cpu.x86_shstk=on`, as `tools/run.sh` does. It exits
with status 77 when the shadow stack is not enabled.

- `shstk_control` is an ordinary frame under the shadow stack.
- `shstk_ra` clears its return address slot on the ordinary stack while
  `spin` runs, and no register holds the address. The only other copy is
  on the shadow stack, which has no DWARF register and is not in the
  stack dump. Upstream perf can sample the shadow stack pointer (`SSP`)
  only. The function restores the slot from the shadow stack (`RDSSP`)
  before returning.
- `shstk_signal` raises a signal whose handler calls `spin`. The kernel
  pushes a restore token on the shadow stack, and the ordinary signal
  frame is unchanged.

```sh
make bin/apx-edge bin/shstk-edge
SCENARIO=apx_ra tools/run.sh apx-edge
SCENARIO=apx_cfa tools/run.sh apx-edge
for s in shstk_control shstk_ra shstk_signal; do SCENARIO=$s tools/run.sh shstk-edge; done
```

`make check-cases` checks the rules where `spin`'s caller is unwound, the
clobbered locations and the SHSTK property, and runs the programs where
the CPU allows.

### Same virtual address in two processes

`make same-address` builds two pairs of non-PIE x86-64 executables with
distinct leaf and caller names: `same-address-{a,b}` (`.eh_frame`) and
`same-address-debugframe-{a,b}` (`.debug_frame` only for the workload
functions). In each pair both leaves occupy the same virtual address
range with different stack frame sizes, so reusing one executable's
unwind table for the other fails to recover the caller and `main`.
Record both processes together and check each sample against the PID and
range reported by the corresponding executable.

```sh
make same-address
tools/run-same-address.sh
tools/run-same-address.sh --debugframe
```

The check requires overlapping sampling intervals. Every sampled IP in the
shared range must resolve to the correct leaf and executable for its PID.
Both unwinders must also recover the matching caller and `main`. Increase
`ROUNDS` for longer runs. The recording directory stores the executable
prefix, PID and range files for rechecking with
`tools/check_same_address.py`.

### Local `debuginfod` separate `.debug_frame`

`tools/run-debuginfod.sh` builds a stripped C executable and shared library
whose workload functions have no runtime `.eh_frame` FDEs, no `.debug_frame`,
and no `.gnu_debuglink` (only CRT startup objects retain `.eh_frame`), serves
their split `.debug` files using `debuginfod -F` when installed (or
`tools/debuginfod_server.py` on `127.0.0.1` otherwise), waits until both build
IDs are indexed, and records twice into isolated `--buildid-dir` directories
with explicit `PERF_CONFIG=/dev/null` and cleared `DEBUGINFOD_URLS` for the
control. The control must fail to recover stripped callers. With
`--debuginfod`, libdw must recover every `c_shlib` chain. The script passes
`--allow-libunwind-prefix` to `compare.py` because some libunwind builds
cannot read `.debug_frame`. They may stop at the leaf (`spin`) only; a
partial caller chain, wrong callers and unparsed frames still fail the
check. The script
also runs `bin/dwfl-sources` directly against `DEBUGINFOD_URLS` if built.
Use a `RECORD_PERF` built with `libdebuginfod` support
(`HAVE_DEBUGINFOD_SUPPORT`).

```sh
RECORD_PERF=/usr/bin/perf EVENT=cpu-clock:u tools/run-debuginfod.sh
```

## Other architectures

Except for the i386 programs, which run on an x86-64 kernel, these
programs are cross-compiled and checked offline. Record them on the
target. [Architecture support](#architecture-support) lists the coverage
and gaps for each architecture.

### 32-bit x86 programs

`make m32-cases` builds the C workload and its shared library as 32-bit x86
programs, which run on an x86-64 kernel with `CONFIG_IA32_EMULATION`.
The kernel records their user registers with `PERF_SAMPLE_REGS_ABI_32`.

| Binary | Notes |
|---|---|
| `c-gcc-O2-m32`, `c-clang-O2-m32` | `.eh_frame` CFI |
| `c-gcc-O2-fp-m32` | frame pointers in addition to CFI |
| `c-gcc-O2-debugframe-m32` | workload CFI only in the executable's and shared library's `.debug_frame` |
| `c-gcc-O2-debugframe-split-m32` | separate `.debug` files located through each object's `.gnu_debuglink` |
| `c-gcc-O2-debugframe-gz-m32` | zlib-compressed `.debug_frame` in both objects |
| `corner-gcc-O2-m32`, `corner-clang-O2-m32`, `corner-gcc-O2-fp-m32` | `corner` with i386 plugins in `bin/m32/` |
| `edge-m32` | i386 edge cases: `%ebp < %esp` without CFI (`ebp_below_sp`), custom CFI-less RT/legacy signal restorers separated (`x86_sa_restorer`) and adjacent with no padding as in musl (`x86_sa_restorer_adj`; handler sampling exercises RT `pc - 1` landing in the legacy restorer), a CFI-less FP frame with caller `%ebp == 0` (`ebp_zero_outer`), samples in a PC thunk with CFI (`pc_thunk`, `__x86.get_pc_thunk.si`) and without (`pc_thunk_nocfi`), and in the vDSO's `__kernel_vsyscall`, called from glibc's `syscall()` (`vdso_syscall`) |
| `datarel-m32` | `.eh_frame` FDE whose `initial_location` is `DW_EH_PE_datarel`, relative to the GOT (`DT_PLTGOT`) as in libgcc (`datarel`), and an identical function with a `DW_EH_PE_pcrel` FDE (`pcrel`) |

The build needs 32-bit multilib support (`gcc-multilib` on Debian and
Ubuntu). `M32` replaces the default `-m32` flag, for example to add
`--sysroot`.

```sh
make m32-cases
tools/run.sh c-gcc-O2 c-gcc-O2-m32 c-clang-O2-m32 c-gcc-O2-fp-m32
SCENARIO=c_signal tools/run.sh c-gcc-O2-m32 c-gcc-O2-fp-m32
make check-m32-cases
SCENARIO=pcrel tools/run.sh datarel-m32
SCENARIO=datarel tools/run.sh datarel-m32
for s in x86_sa_restorer x86_sa_restorer_adj pc_thunk pc_thunk_nocfi vdso_syscall; do SCENARIO=$s tools/run.sh edge-m32; done
SCENARIO=c_shlib tools/run.sh c-gcc-O2-m32 \
    c-gcc-O2-debugframe-m32 c-gcc-O2-debugframe-split-m32 c-gcc-O2-debugframe-gz-m32
```

`check-m32-cases` checks the ELF class, debug links and checksums, compression
and FDE coverage of the callback chain without sampling. It also checks
the i386 plugin search path, CFI in both plugins, and the CFI of the
thunks and their loops in `edge-m32`. Keep the two
`.debug` files next to their binaries for replay.

`c_shlib` requires every sample in `spin` to unwind through `shlib_cb`,
`lib_inner`, `lib_outer`, `scenario_shlib` and `main` in order. It also
works with `c-gcc-O2` and `c-musl-O2`. On x86-64, check the ordinary
`c-gcc-O2-m32` control first. A perf build that selects the wrong backend
for an i386 process can fail even with `.eh_frame` present.

### Cross-compiled multi-architecture fixtures

`make cross-<arch>` builds the C workload and its shared library for
`aarch64`, `riscv64`, `armhf`, `s390x`, `loongarch64` and `ppc64le`
(`-O2`, `-fp`, `-debugframe`, `-debugframe-split`, `-no-eh-frame-hdr`,
plus `-nocfi` on `riscv64`, and `-exidx` and `-fp-arm` on `armhf`). For
`aarch64`, `armhf` and `riscv64` it also builds architecture-specific
edge fixtures (`edge-aarch64`, `edge-armhf`, `edge-riscv64`,
`edge-riscv64-zcmp`). Override compilers with `CROSS_<ARCH>_CC` and
verify ELF headers, `.debug_frame` coverage, debuglink CRCs,
`.ARM.exidx`, and custom CFI offline with `make check-cross-<arch>`
(`tools/check_cross.py`):

```sh
make check-cross-aarch64
make check-cross-riscv64
make check-cross-armhf
make check-cross-ppc64le
```

On the target, `tools/run.sh` runs the `c_signal`, `c_pthread` and
`c_shlib` scenarios for these workloads, for example
`SCENARIO=c_shlib tools/run.sh c-armhf-O2 c-armhf-O2-exidx`.

- `edge-aarch64` (`src/aarch64/edge.S`): SVE frame with `UNW_AARCH64_VG` (DWARF reg 46) in a CFA expression, frameless leaf with `x29 = 0` and live `x30`, and CFI-less `rt_sigreturn` trampoline (`svc #0`).
- `c-armhf-O2-exidx` has unwind tables only in `.ARM.exidx` and
  `.ARM.extab` (`-g0 -funwind-tables`), as distribution binaries without
  debug info do. libdw reads no EHABI tables. `c-armhf-O2-fp-arm` keeps
  frame pointers in ARM mode, where the frame pointer is `r11`, while the
  default Thumb-2 build uses `r7`.
- `edge-armhf` (`src/arm/edge.S`): A32 → Thumb-2 → A32 interworking with LR saved in VFP `s0` (`.cfi_register 14, 64`), `.ARM.exidx` `.cantunwind` leaf, and EABI `rt_sigreturn` trampoline.
- `edge-riscv64` covers an `s0` frame without CFI (`nocfi_fp`), a CFA expression across a saved and restored epilogue state (`vec_epilogue`), an `rt_sigreturn` trampoline and the two RV64GC cases below.
- `edge-riscv64-zcmp` runs a fixed workload on **RV64 with Zcmp**. Zcmp shares encodings with Zcd, so this standalone executable uses no RV64GC loader or libc. The runner skips it during automatic discovery.

#### RISC-V fallback unwinding

Each check requires every sample in `spin` to include the wrapper and its
caller in order. The wrappers have no CFI. Run these on RV64GC with a
dual-backend perf build.

```sh
SCENARIO=c_jalr tools/run.sh edge-riscv64
SCENARIO=save_restore tools/run.sh edge-riscv64
```

- `c_jalr` expects `spin → riscv_c_jalr → main`. The two-byte call sets `ra` to `pc+2`. Subtracting four lands on the preceding `c.sdsp`.
- `save_restore` expects `spin → riscv_save_restore → main`. The compiler uses `-msave-restore` to call a libgcc save helper through `t0` (x5). The helper has already returned when `spin` runs.

`make check-cross-riscv64` resolves the wrapper's entry call and tail jump
to `__riscv_save_1` and `__riscv_restore_1` by address, including relaxed
jumps and libgcc aliases. These helpers save and restore `ra` and `s0`.

Run `SCENARIO=zcmp tools/run.sh edge-riscv64-zcmp` only on a Zcmp target.
The expected chain is `spin → riscv_zcmp → _start`. The instruction
`cm.push {ra,s0}, -16` saves `ra` at CFA−16 and `s0` at CFA−8. The wrapper
clears `s0` before calling `spin` and returns with `cm.popret`.

The build requests Zcmp in `Tag_RISCV_arch`. Assemblers that reject
`-march=rv64imafd_zca_zcmp` declare only Zca among the compressed
extensions. The checker accepts that omission only for builds marked
`riscv_zcmp_untagged`. Use `llvm-objdump -d --mattr=+zca,+zcmp` to
disassemble those binaries.

For an execution smoke test without perf, use QEMU with Zcd disabled.

```sh
qemu-riscv64 -cpu rv64,c=false,zca=true,zcd=false,zcmp=true bin/edge-riscv64-zcmp
qemu-riscv64 -cpu rv64,c=false,zca=true,zcd=false,zcmp=true bin/edge-riscv64-zcmp-wide
qemu-riscv64 -cpu rv64,c=false,zca=true,zcd=false,zcmt=true bin/edge-riscv64-zcmt
qemu-riscv32 bin/edge-riscv32-cjal
```

`edge-riscv64-zicfiss` needs a kernel that enables the Zicfiss shadow
stack (`PR_SET_SHADOW_STACK_STATUS`). It exits with status 77 otherwise,
as it does under `qemu-riscv64`.

`edge-riscv64` also runs `millicode` and `vlenb`.

```sh
SCENARIO=millicode tools/run.sh edge-riscv64
SCENARIO=vlenb tools/run.sh edge-riscv64
SCENARIO=zcmp_wide tools/run.sh edge-riscv64-zcmp-wide
SCENARIO=zcmt tools/run.sh edge-riscv64-zcmt
SCENARIO=c_jal tools/run.sh edge-riscv32-cjal
SCENARIO=zicfiss tools/run.sh edge-riscv64-zicfiss
```

- `millicode` expects `spin → riscv_millicode → main`. The wrapper saves `ra` and `s0`–`s11` in a 112-byte frame, the RV64 size of `cm.push {ra,s0-s11}`, then calls `spin` before restoring. It has no CFI, and it clears `s0`.
- `vlenb` expects `spin → riscv_vlenb → main`. The CFA expression is `sp + vlenb + 64` (`vlenb` is CSR `0xC22`, DWARF register 7202). The return address of the call sits under `DW_CFA_def_cfa_offset` while that expression is still current. A perf sample does not include `vlenb`, so this run exits nonzero until the register is recorded.
- `zcmp_wide` expects `spin → riscv_zcmp_wide → _start`. The frame is `{ra,s0-s11}` and the function uses both `cm.pop` and `cm.popretz`.
- `zcmt` expects `spin → riscv_zcmt → _start`. `cm.jalt 32` writes `ra = pc+2` and loads the target from `jvt` index 32.
- `zicfiss` expects `spin → riscv_zicfiss → _start`. The wrapper pushes `ra` with `sspush` and keeps no copy on the ordinary stack. Its CFI says that `ra` is saved at the address in `ssp` (`DW_CFA_expression` with `DW_OP_bregx 4113`, CSR `0x011` + 4096), which perf neither samples nor dumps. It reads `ra` back from the shadow stack before `sspopchk`.
- `c_jal` expects `spin → riscv_c_jal → _start` on RV32. `c.jal` is the other `pc+2` link. That 16-bit encoding is `c.addiw` on RV64.

### s390x, LoongArch, and PowerPC64 ELFv2

These standalone binaries build with Clang when the GNU cross compiler
is absent. `make check-arch-edges` checks them without a libc.

```sh
make check-arch-edges
qemu-s390x bin/edge-s390x
qemu-s390x bin/edge-s390x-frames
qemu-loongarch64 bin/edge-loongarch64
qemu-ppc64le bin/edge-ppc64le
qemu-ppc64le bin/edge-ppc64le-savegpr
SCENARIO=s390_backchain tools/run.sh edge-s390x
SCENARIO=s390_sigreturn tools/run.sh edge-s390x-frames
SCENARIO=s390_packed tools/run.sh edge-s390x-frames
SCENARIO=la_frame tools/run.sh edge-loongarch64
SCENARIO=ppc_local tools/run.sh edge-ppc64le
SCENARIO=ppc_savegpr tools/run.sh edge-ppc64le-savegpr
```

- `s390_backchain` expects `spin → s390x_backchain → _start`. The wrapper stores the incoming `r15` at `0(r15)` and `r14`/`r15` in the caller's save area, then clears `r11`. The binary has `.eh_frame` and no `.eh_frame_hdr`. `s390x_sigreturn_tramp` is `lghi r1,173; svc 0`.
- `s390_sigreturn` raises `SIGUSR1` and `SIGUSR2` in `s390x_sig_loop` with handlers installed through `rt_sigaction` with CFI-less restorers. `SIGUSR1` has `SA_SIGINFO` and returns through `svc 173` (`rt_sigreturn`). `SIGUSR2` has none, so the kernel builds the older non-RT signal frame, and its restorer is `svc 119` (`sigreturn`), as glibc uses for such handlers. The chains are `spin_rt → s390x_rt_handler → s390x_rt_sigreturn_tramp → s390x_sig_loop → _start` and the same with `spin_legacy`, `s390x_legacy_handler` and `s390x_sigreturn_tramp`.
- `s390_packed` expects `spin → s390x_packed → _start`. The CFI-less wrapper uses the `-mpacked-stack -mbackchain` layout: the back chain is the topmost word of the 160-byte save area (offset 152) and `r14` is saved two words below it (136), instead of the back chain at 0 and `r14` at 112.
- `la_frame` expects `spin → la_frame → _start`. The CIE uses `r3` as the CFA and column 1 (`r1`) as the return address. The wrapper saves `ra` and `fp`, then clears `fp`, and has no CFI of its own.
- `ppc_local` expects `spin → ppc_backchain → ppc_entry → _start`. `ppc_entry`'s local entry is 8 bytes after the global entry (outside every FDE) with full CFA+LR CFI, and `ppc_backchain` is a CFI-less ELFv2 backchain frame (`*r1` -> caller SP, `16(caller SP)` -> LR). An unwinder that reports the incoming LR before following the backchain shows `ppc_backchain` twice.
- `ppc_savegpr` runs `ppc_save_frame`, which saves `r29`–`r31` and LR by calling the ELFv2 routine `_savegpr0_29` before it allocates its frame, and tail-branches to `_restgpr0_29` after freeing it, as GCC does at `-Os`. The routines are the ABI's sample implementation and have no CFI. Samples in `spin` expect `spin → ppc_save_frame → ppc_save_loop → _start`. In `_savegpr0_29`, LR returns to `ppc_save_frame`, whose own return address is still in `r0` (`DW_CFA_register lr, r0`), so the chain is `_savegpr0_29 → ppc_save_frame → ppc_save_loop → _start`. `_restgpr0_29` runs after the frame is gone and returns to `ppc_save_loop` with the LR it loads from `16(r1)`. Until its `mtlr`, LR still points into `ppc_save_frame`, so the expected chain is `_restgpr0_29 → ppc_save_loop → _start`.

### exidx hole, x32, and AArch64 stacks

```sh
make check-more-edges
```

- `edge-armhf-exidx` leaves `before_exidx` before the first `.ARM.exidx` entry, the hole glibc has at the start of armhf `.text`.
- `edge-armhf-interwork` transitions `arm_outer` (ARM) -> `thumb_mid` (Thumb-2, 8-byte-aligned `.pad #28` / `.save {r4, r5, lr}`, odd symtab address with even `.ARM.exidx` entry) -> `arm_leaf` (ARM) via `blx`.
- `edge-armhf-ehabi` describes its functions only with `.ARM.exidx` and
  `.ARM.extab` opcodes that the other fixtures do not use. Each scenario
  expects `spin → <scenario> → main`:
  - `ehabi_vsave`: `.vsave {d8-d9}` after `vpush` (`0xc9`).
  - `ehabi_fstmfdx`: D8–D9 saved as if by `FSTMFDX` (`0xb3`), whose
    format word makes the save area 20 bytes.
  - `ehabi_setfp`: `.setfp r11, sp, #4` (`0x9b`, vsp = r11), then `sp`
    aligned down to 64 bytes.
  - `ehabi_bigpad`: `.pad #1088`, encoded as `0xb2` with a two-byte
    ULEB128.
  - `ehabi_long`: an `__aeabi_unwind_cpp_pr1` entry in `.ARM.extab`.
  - `ehabi_generic`: a `__gxx_personality_v0` entry in `.ARM.extab`, whose
    opcodes follow the personality pointer in the compact format, before
    the LSDA. The program has no C++ runtime, so it defines a stub routine
    of that name.
- `edge-x32` is ELFCLASS32 and `EM_X86_64`. `qemu-i386` rejects it. perf must not use the i386 unwinder.
  A full x32 workload (`-mx32` with libc) is intentionally left out. It
  would need x32 libc packages and a kernel with `CONFIG_X86_X32_ABI`
  enabled at boot, which distribution kernels usually do not provide.
- `edge-aarch64-gcs` stores `x30` with `gcsstr`. The guarded control stack is outside the ordinary stack dump. qemu-aarch64 raises SIGILL on that instruction.
- `edge-aarch64-sve` spills scalable vectors across a call to `sve_leaf`.
  The CFA in `sve_frame` depends on the vector length register (VG, r46).
- `edge-aarch64-sve-sig` spills live SVE vectors (`VG`/r46 CFA expression) both
  across a synthetic `.cfi_signal_frame` (`"zRS"` CIE) trampoline
  (`sve_sig_frame -> sve_sig_tramp -> sve_sig_handler -> sve_sig_leaf`) and
  across a real Linux AArch64 `rt_sigaction`/`tgkill(SIGUSR1)` delivery
  (`sve_sig_real_frame -> [SIGUSR1] -> sve_real_handler -> sve_sig_leaf`).
- `edge-aarch64-sme` (scenario `sme_vg`, `spin → sme_switch →
  sme_sve_frame → _start`). `sme_sve_frame` runs in streaming mode and
  keeps an SVE vector live across its call, so its CFA depends on VG with
  the streaming vector length. `sme_switch` calls the non-streaming `spin`,
  so it saves VG before `smstop` and describes the save with
  `DW_CFA_offset vg`, as the AArch64 DWARF ABI requires. perf samples VG
  from the non-streaming vector length, so the caller's CFA needs the
  saved VG. The program sets the non-streaming vector length to 16 bytes
  and the streaming one to 64 or 32, and exits with status 77 when they
  cannot differ. Record it on a CPU with SVE and SME.
- `edge-aarch64-bigframe` allocates a 40 KiB stack frame in `bigframe_outer`
  before calling `bigframe_leaf`, emitting a multi-byte ULEB128
  `DW_CFA_def_cfa_offset >= 40960`.
- `edge-aarch64-scs` initializes a separate shadow stack before entering
  Clang's `-fsanitize=shadow-call-stack` code. `scs_clang` also spills the
  link register on the ordinary stack. Its callee `scs_ra_only` saves it
  only at `x18 - 8`, outside the recorded stack, then calls `scs_leaf`.
- `edge-aarch64-pac-bkey` builds with `-mbranch-protection=pac-ret+b-key`
  (emitting a `"zRB"` CIE augmentation and `DW_CFA_AARCH64_negate_ra_state`)
  and pairs it with `pac_pc_fn`, which emits `DW_CFA_AARCH64_negate_ra_state_with_pc`
  (`0x2c`, FEAT_PAuth_LR).

`check-more-edges` verifies these binaries statically (ELF headers,
`.ARM.exidx`, `.ARM.extab`, `.eh_frame` and custom CFI opcodes) without
running them. It also checks and runs the x86-64
[`cfi-jump`](#clang-cfi-cfi-jump) fixture. Record the EHABI scenarios on
an armhf host:

```sh
for s in ehabi_vsave ehabi_fstmfdx ehabi_setfp ehabi_bigpad ehabi_long ehabi_generic; do
    SCENARIO=$s tools/run.sh edge-armhf-ehabi
done
```

### AArch64 pointer authentication

Three AArch64 programs run the chain `main > pac_cross_dso > lib_outer >
lib_inner > pac_spin > pac_leaf`. The short leaf function runs often
enough to be sampled in its signing and return sequences.

| Binary | Notes |
|---|---|
| `pac-aarch64-control` | no return address signing |
| `pac-aarch64-exe` | executable built with `-mbranch-protection=pac-ret+leaf`, unsigned `libpac-unsigned.so` |
| `pac-aarch64-dso` | unsigned executable, `libpac-signed.so` built with `-mbranch-protection=pac-ret+leaf` |

Signed code carries `DW_CFA_AARCH64_negate_ra_state` in its CFI. The
signed variants exit with an error on CPUs without address authentication.
`AARCH64_CC` selects the compiler, for example `aarch64-linux-gnu-gcc`
for building on another host. Record on an AArch64 machine:

```sh
make bin/pac-aarch64-control bin/pac-aarch64-exe bin/pac-aarch64-dso
SCENARIO=pac_leaf tools/run.sh pac-aarch64-control pac-aarch64-exe pac-aarch64-dso
```

## Language runtimes and JIT code

`make check-runtimes` runs the Haskell, Swift, Wasmtime, .NET, Julia and
Erlang workloads without perf permissions. It verifies a common 32-bit
checksum after three rounds and checks the four jitdumps. To check a
single JIT, run e.g. `tools/run-jit.sh --check julia`. On Ubuntu 26.04,
the optional packages are `ghc`, `swiftlang`, `dotnet-sdk-10.0` and
`erlang-base`. Install Wasmtime and Julia separately on `PATH`.

### V8 JIT unwind metadata

`tools/run-v8.sh` uses Node.js to generate three optimized JavaScript frames
(`v8Outer > v8Inner > v8Spin`) with inlining disabled. It records once on
the monotonic clock used by V8's jitdump, then runs `perf inject --jit`
to supply the generated code and unwind metadata to offline reporting.
Node.js must expose `--perf-prof` and `--perf-prof-unwinding-info`.

```sh
tools/run-v8.sh
# Reopen the two recordings printed by the runner.
tools/compare.py --perf "$PERF" --v8 data/v8.XXXXXX/{v8.raw,v8.jit}.data
```

Set `NODE` to select the Node.js executable, or use the same `DATA`,
`ROUNDS`, `FREQ`, `STACK`, `EVENT`, and `RECORD_PERF` overrides as for
`run.sh`. `RECORD_PERF` also performs the injection. Each invocation
prints its own directory under `DATA` containing both recordings, the
jitdump, and the generated ELF files. Keep this directory at its original
path so perf can reopen the generated files.

The V8 summary pairs samples in injected `v8Spin` with the raw recording
and shows their mean raw depth. It counts recovery of `v8Inner` and
`v8Outer` in order for each unwinder. Differences in caller recovery
are results from the fixture. The command exits nonzero if the injected
report contains no samples in `v8Spin`, the raw report lacks matching
samples, or perf fails.

### Wasmtime, .NET, Julia and Erlang JITs

Each workload runs a hot loop with two callers. The runner records once
with the monotonic clock, checks that the jitdump contains code for all
three methods, then runs `perf inject --jit` and compares both files.

```sh
tools/run-jit.sh wasmtime
tools/run-jit.sh dotnet
tools/run-jit.sh julia
tools/run-jit.sh erlang
# Replay a pair from the directory printed by the runner.
tools/compare.py --perf "$PERF" --no-inline --jit-runtime julia data/julia.XXXXXX/julia.{raw,jit}.data
```

| Runtime | Workload and requirements |
|---|---|
| Wasmtime | `wasmOuter > wasmInner > wasmSpin` in a WAT module, with `--profile=jitdump -C inlining=n` |
| .NET 10 SDK | `DotnetOuter > DotnetInner > DotnetSpin` with `DOTNET_PerfMapEnabled=2` and tiered compilation disabled |
| Julia | `juliaOuter > juliaInner > juliaSpin` with `ENABLE_JITPROFILING=1`, requires a build with perf JIT events |
| Erlang/OTP with JIT | `outer/2 > inner/1 > spin/2` with `+JPperf dump +JPperf fp` for jitdump and frame pointers |

Use the same recording overrides as `run-v8.sh`, with `ROUNDS` defaulting
to 1000. Keep the recording directory in place for replay. For .NET and
Erlang the runner temporarily links `/tmp/jit-<pid>.dump` to a file there.
Erlang can generate thousands of small ELF files. With .NET 10,
`perf inject` can warn about invalid code sizes for runtime stub ranges
that contain no code bytes. The dump check requires code bytes for each
workload method.

The JIT summary, including `--v8`, selects injected leaf samples using
`perf script --hide-call-graph`. Before selecting the hot loop, it checks
that every raw and injected sample matches by TID, timestamp, occurrence
and IP. Missing or extra samples, mismatched IPs and a missing injected
leaf fail the check. The leaf, inner and outer counts
show how many injected chains recover each successive frame. Empty
chains count as misses. Recovery rates are informational because the
runtimes differ in the unwind information they provide.

### CPython perf trampolines

`tools/run-python.sh` runs `src/python/workload.py` with `-X perf_jit`.
The Python chain `py_outer > py_bridge > py_callback > py_spin > py_hot`
crosses into C twice. `py_bridge` and `py_hot` come from a small extension
module that the runner compiles against the selected Python's headers.
CPython writes a jitdump with unwind information for each trampoline. The
runner records once and injects the jitdump into a second recording.

```sh
PYTHON=/path/to/python3.13 tools/run-python.sh
tools/compare.py --perf "$PERF" --python data/python.XXXXXX/{python.raw,python.jit}.data
```

`PYTHON` must be CPython 3.13 or newer built with perf trampoline support.
`CC` selects the extension compiler. The other overrides are the same as
for `run-v8.sh`. CPython always opens `/tmp/jit-<pid>.dump`. The runner
links that path to a file in its recording directory and removes the link
after the injection. For samples in `py_hot`, the report counts recovery of each
Python frame and `py_bridge` in the raw and the injected recording.

### Moved JIT code

`make bin/jitmove` builds an x86-64 program that writes its own jitdump for
one function, `jitmove_spin`, with `.eh_frame` unwind information. It runs
the function, copies it to a new address, emits `JIT_CODE_MOVE`, unmaps
the old copy, and runs it again. Run it with `tools/run-jitmove.sh`:

```sh
make bin/jitmove
tools/run-jitmove.sh
tools/run-jitmove.sh --strict
tools/run-jitmove.sh --strict --tmp
```

`tools/check_jitmove.py` reads the two address ranges printed by the
workload. Each sample in either range must resolve to `jitmove_spin` in
the same generated ELF file. Otherwise the check exits nonzero. It also
reports how often each unwinder recovers `jitmove_caller` before and after
the move. Pass `--strict` to require both unwinders to show
`jitmove_spin` and `jitmove_caller` in every sample before and after the
move.

### Reusing a JIT address

```sh
make bin/jitmove
EVENT=cpu-clock:u tools/run-jitmove.sh --reuse
EVENT=cpu-clock:u tools/run-jitmove.sh --reuse --strict --tmp
EVENT=cpu-clock:u tools/run-jitmove.sh --reuse --strict --tmp --extended
```

Pass `--header-extra N` to pad the jitdump header by `N` bytes, or
`--extended` with `--reuse` to run `0`, `8`, and `4096` extra bytes and
require byte-identical generated `.text` sections, source lines, and
strict first-phase caller recovery and second-phase single-frame stops
(even without `--strict`) against the standard header.

Pass `--tmp` to place `perf inject --jit`'s generated `jitted-*.so` files
directly in `/tmp` (and clean them up on exit). perf's libdw backend
recognizes generated files by the `/tmp/jitted-` prefix when it computes
their load base, so compare `--reuse --strict` with and without `--tmp`.

Two `JIT_CODE_LOAD` records describe different functions at one address.
The checker separates samples by monotonic load time and requires each
phase to resolve to its own symbol and generated ELF file. It checks
`JIT_CODE_DEBUG_INFO` with GNU `addr2line` at sampled offsets
(`jitmove.pseudo` lines 11 and 21). Only the first function has unwind
information. The second uses a larger frame, so reusing the first
function's CFI would read the wrong stack slot. Caller recovery is
reported separately for each phase. Add `--strict` after `--reuse` to
require both unwinders to show the matching JIT leaf in every sample,
recover `jitmove_caller` in every first-phase sample, and stop after
the single matching leaf with no additional frames (including
`[unknown]`) in every second-phase sample. This tests that specific
unwinding behavior.
An unwinder with a fallback can recover a caller without CFI.

### Haskell stacks and Swift async functions

```sh
make bin/haskell bin/swift-async
SCENARIO=ghc_stack tools/run.sh haskell
SCENARIO=swift_async tools/run.sh swift-async
```

The GHC case runs `ghcOuter > ghcInner > ghcSpin` on the Haskell stack.
The report recognizes GHC's unboxed worker names. The Swift case calls
`swiftSpin` from `swiftInner` after `await Task.yield()`. The scenario
reports recovery of the resumed function and `swift_job_run` on the
worker thread. The suspended `swiftOuter` belongs to the logical async
chain and need not appear on the worker's native stack.

### OCaml 5 stack switches

Build the native OCaml workload with `make bin/ocaml`. It requires OCaml 5
with native code support. Set `OCAMLOPT` to select the compiler.

The effect case performs an effect and spins on the resumed fiber. The
callback case enters C and then uses `caml_callback` to spin in OCaml.
The DWARF rules for both cases have to follow links between physical
stacks. These links can lead outside the stack bytes captured by perf.

```sh
make bin/ocaml
SCENARIO=ocaml_effect tools/run.sh ocaml
SCENARIO=ocaml_callback tools/run.sh ocaml
```

For samples in `ocaml_spin`, the scenario report counts how far each
unwinder gets through the expected caller sequence, allowing intervening
runtime frames. A chain that stops at a stack switch contributes to the
counts up to that point. With no scenario selected, the workload runs
both cases and gets the standard comparison report.

### Go stack growth with gc and gccgo

Build the same Go source with the standard Go compiler and gccgo. The
optional `go-gccgo` target uses an x86-64 Linux gccgo toolchain that
supports `-fsplit-stack`. Set `GCCGO` to select the compiler and
`GCCGO_LINKER` to select a split-stack-aware linker. The default is gold.

```sh
make bin/go bin/go-gccgo
SCENARIO=go_stackgrow tools/run.sh go go-gccgo
```

Both fixtures retain a 1 KiB array in each recursive frame. The gc
workload recurses through 33 frames, causing its stack to grow by copying.
The gccgo workload runs until it detects an address gap between adjacent
frames, then immediately enters the hot loop. This places a
`__morestack` frame close to the sampled stack pointer. The scenario
report counts recovery of the recursive frame, the split-stack frame,
and recognized stack roots. The gccgo build links libgo statically.

### Go asynchronous preemption

`make bin/go-preempt` builds a Go program in which two goroutines share
one P and spin in loops without calls. The runtime switches between them
only by asynchronous preemption: it sends SIGURG and makes the interrupted
goroutine call `runtime.asyncPreempt` from the interrupted instruction.
The return address of that call is not preceded by a call instruction.

```sh
make bin/go-preempt
SCENARIO=go_preempt tools/run.sh go-preempt
```

The runner does not sample this program. It records an execute breakpoint
on `runtime.doSigPreempt` (in the signal handler) and on
`runtime.asyncPreempt2` (after the goroutine resumes), with a sample on
every hit. `EVENT` and `FREQ` do not apply. The scenario report counts
recovery of the injected `asyncPreempt` frame and the goroutine's callers.
For the handler, it counts recovery of the signal trampoline and, past the
signal frame, the interrupted `main.preemptSpin`. The handler runs on a
separate signal stack, so the recorded stack dump does not include the
interrupted goroutine's stack.

## Other recording modes and tools

### Deferred user callchains

On kernels and perf builds supporting `--call-graph fp,defer`, compare
three independent recordings of the same frame-pointer workload.

```sh
make bin/c-gcc-O2-fp bin/corner-gcc-O2-fp
EVENT=cpu-clock:u tools/run-defer.sh c-gcc-O2-fp corner-gcc-O2-fp
NORECORD=1 tools/run-defer.sh c-gcc-O2-fp corner-gcc-O2-fp

make bin/c-clang-O2-fp bin/c-gcc-O2-fp
EVENT=cpu-clock:u SCENARIO=c_shlib tools/run-defer.sh c-clang-O2-fp c-gcc-O2-fp
NORECORD=1 SCENARIO=c_shlib tools/run-defer.sh c-clang-O2-fp c-gcc-O2-fp
```

Once `make m32-cases` is built, `tools/run-defer.sh c-gcc-O2-fp-m32`
exercises compat 32-bit deferred frame pointers.

The script records with `--all-user`, including when `EVENT` is set.
It verifies the recorded modes with `perf evlist -v`. It counts
`PERF_RECORD_CALLCHAIN_DEFERRED` records in `perf script -D` and requires
at least one in the deferred recording and none in the other two. It
reports mean user depth and the shares of samples with a caller and a
recognized stack root. Inline expansion is disabled.

By default the script uses perf's default DWARF backend. With
`SCENARIO=c_shlib` it uses both DWARF backends and defaults to
`c-clang-O2-fp`. The executable and library keep frame pointers even in
`spin`. Each replay, including ordinary and deferred FP, must recover
`spin -> shlib_cb -> lib_inner -> lib_outer -> scenario_shlib -> main`
for every qualifying sample. DWARF checks all samples in `spin`. For
ordinary and deferred FP, the checker uses the recorded symbol offset
and the executable's CFI to exclude samples before the frame pointer
is set up or after it is restored. The kernel can skip `shlib_cb` there.
Keep the recorded executable in place for replay. Each recording must
have at least one qualifying sample.

Recordings go under `$DATA/defer` (default `data/defer`). The script uses `flock` to
serialize access per program. Replay requires the `.complete` marker
written after all three recordings succeed. Depth, caller and root rates
are report-only. An incomplete set, wrong mode or report without any user
frames fails the check.

### Checking callers against branch records

The two unwinders can agree on a wrong chain. With `BRANCHES=1`, `run.sh`
also records each sample's user space branch stack of calls and returns
(`BRANCH_FILTER`, default `any_call,any_ret,u,save_type`). It then runs
`tools/check_branches.py`, which builds a reference for the innermost
callers from the hardware records:

```sh
BRANCHES=1 tools/run.sh c-gcc-O2 rust-release go
```

Walking the branch stack from the newest entry, each return cancels the
next older call. The calls that remain had not returned when the sample
was taken. Each of them must enter the function that contains the next
newer call site. The reference ends at the first call that breaks this,
for example at a signal handler, which the kernel enters without a call.
A DWARF caller agrees with the reference if it lies inside the
corresponding call instruction. The report counts chains that agree,
disagree, or stop before the end of the reference. Neither the reference
nor its length depends on either unwinder.

The newest record can be missing. On AMD Zen 5, an occasional
sample lacks its newest call or return. The checker discards a reference
whose newest call was made by the sampled function itself. A newest call
that enters a different function is either a tail call or a missing record.
For such samples, a chain that agrees from caller 2 is counted separately.
Mismatches at caller 1 that both unwinders share usually come from these
records. On Intel, `BRANCH_FILTER=stack,u` records the LBR call stack
instead.

### Converting DWARF callchains with `perf inject`

`tools/run-convert-callchain.sh` records `c-gcc-O2` (`c_shlib` and
`c_signal`, or any listed programs) and runs
`tools/check_convert_callchain.py` to convert each recording with
`perf inject --convert-callchain` for both `libunwind` and `libdw`. It
checks that `perf evlist -v` keeps `CALLCHAIN` and drops `REGS_USER` and
`STACK_USER`, and that every `--no-inline` chain matches direct replay of
the raw recording.

```sh
tools/run-convert-callchain.sh
tools/check_convert_callchain.py --perf "$PERF" data/*.data
```

Set `INJECT_PERF` to run `perf inject` with a separate perf binary.

### Checking unwinder fallback lists

`tools/check_unwind_fallback.py` replays recordings with `unwind.style`
set via `PERF_CONFIG` to `FIRST`, `SECOND`, and `FIRST,SECOND` (default
`libunwind,libdw`), checking that non-empty chains from the first backend
are kept unchanged, empty first chains fall through to a non-empty second
chain, and no sample is empty in both backends. Pass `--require-fallback`
to require at least one fallback sample.

```sh
tools/check_unwind_fallback.py --perf "$PERF" --require-fallback data/frame-lld-wide.frame_lld.data
```

### Checking `addr2line.style` backends

`tools/check_addr2line.py` replays `inlines-cpp` recordings across each
configured `addr2line.style` backend (default `libdw,llvm,addr2line`) and
requires every sample in `inline_leaf(unsigned long)` to recover all four
inlined frames and `inlines.cpp:` source locations.

```sh
tools/check_addr2line.py --perf "$PERF" data/inlines-cpp.cpp_inlines.data
```

### Reporting time at scale

```sh
make scale
EVENT=cpu-clock:u STACK=8192 tools/run.sh scale-functions scale-threads scale-dlopen
```

Compare the `script s lu/dw` columns. One round calls 100,000 x86-64
functions with separate FDEs, starts 1,000 concurrent workers, or loads
and unloads alternating plugins 10,000 times. Set `SCALE_THREADS` to a
smaller count on hosts with a low thread limit. These programs are
excluded from the default run and use one round unless `ROUNDS` is set.

### Comparing Rust and C libunwind

Use one dynamically linked perf executable to replay existing DWARF
recordings with two builds of libunwind, passing the directories
containing the Rust and reference libraries:

```sh
tools/compare_libunwind.py --perf "$PERF" \
    --rust-lib /path/to/rust-libunwind/lib \
    --ref-lib /path/to/c-libunwind/lib \
    --with-libdw --no-buildid-cache --report --bench \
    data/*.data
```

Each directory must contain the libunwind shared libraries required by
perf (or just `libunwind-<arch>.so*` when `--arch <arch>` is selected).
Alternatively, pass `--reference-perf PATH` instead of `--ref-lib` to compare
against a separate perf binary or target runner. The tool checks library paths
with `ldd` and rejects comparisons that load the same library twice. Both runs
select `--unwind-style=libunwind` and disable debuginfod. They disable inline
expansion too, except for `cpp_inlines`, `dwp_mixed` and `compact_debug`, whose
landmarks are inlined frames.
Use `--symfs DIR` to replay against a saved filesystem, `--buildid-dir DIR` or
`--no-buildid-cache` to isolate `PERF_BUILDID_DIR`, `--report` to also diff
`perf report --stdio`, `--bench` to print wall/CPU time and peak RSS, and
`--examples N` to limit mismatch details.

Pass `--with-libdw` to classify every Rust/C difference against `libdw`
(`Rust==libdw`, `C==libdw`, or `all-differ`), and `--allow-rust-libdw-matches`
when testing fixtures where the Rust build intentionally fixes a pinned C
libunwind bug. This exception allows a short or empty C chain when Rust
matches libdw. Every replay must still contain the same sample keys as
the recorded IPs. Pass `--scenario NAME` to check expected exact, landmark
or bounded-stop chains on every replay.

The comparison checks the full user-space IP, symbol and DSO for every
frame, including named callers. A separate `--hide-call-graph` pass counts
samples by TID, nanosecond timestamp and occurrence. Missing or extra
samples and failed reports give a nonzero exit status. By default,
different chains and recordings where either run recovers no callers
also fail. A scenario that expects only the leaf, such as `entry_start`,
needs no callers.
Matching chains can still skip a live frame. Use the
[scenario checks](#scenario-checks) to verify callers independently.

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
ROUNDS=3 DATA=data-small tools/run.sh
tools/memcheck.py --valgrind --perf "$PERF" data-small/*.data
```

When testing ASan or UBSan perf builds, include `unaligned_cfa`,
`stack_dump_short` and `frame-lld-*` recordings to catch misaligned reads
and accesses past the valid stack dump or packed header fields.

## TODO

Further fixtures and tools that could be added.

- Check the CFA at the end of an AArch64 SVE epilogue after `addvl`.
  Require a full CFA reset after the variable-length expression.
- Sample an AArch64 lazy binding in an audit callback. Require the user
  caller exactly once across the extra PLT push. Compare with eager binding.
- Compare unwind rows on both successor paths after BOLT splits a
  function with `remember_state` at entry and CFI after a branch.
- Check LoongArch FDE coverage after partial linking and garbage
  collection. Compare live and discarded functions with a direct link.
- Run the branch check with the Intel LBR call stack
  (`BRANCH_FILTER=stack,u`) and the precise-sampling comparison with PEBS
  (`cycles:upp`).
- Run `tools/check_branches.py` on hardware with branch stack sampling to
  confirm that real records never leave a sample's `brstack` and
  `brstacksym` entries unpaired.
- Add a `dynamic-corner` scenario next to `newline_dso` that loads a
  library from a directory with parentheses in its name, balanced and
  unbalanced, to check the frame parser on real `perf script` output.
- Build an `.eh_frame` variant in `tools/run-stale-buildid.sh`, so a
  libunwind without `.debug_frame` support is exercised by the stale
  cache, and replay a cache filled by `perf buildid-cache --add`.
- Record the process entry of a dynamic PIE (the loader's `_start`), of a
  musl program, and the first instruction of a thread after `clone`, next
  to the static glibc `_start` of `tools/run-entry-start.sh`.
- Promote `experiments/sampling/` to fixtures. The red-zone program saves
  the return address at `rsp-8` and at `rsp`, sampled from the leaf and
  from a same-stack signal handler. The `rsp-8` leaf sample is a bounded
  stop, because the dump cannot contain that slot. The handler sample and
  the `rsp` sample are exact chains. For a blocked `read`, check the
  saved user PC at schedule-out just past the syscall. At the handler
  breakpoint the leaf is `sr_handler`. Compare the interrupted PC after
  `__restore_rt` with the handler's `ucontext`. It should be at the
  syscall with `SA_RESTART` and just past it with `EINTR`.
- Add hand-written CFI for four expression opcodes, each next to a plain
  `DW_OP_breg` control: `DW_OP_call_frame_cfa` inside a return-address
  rule, `DW_OP_entry_value` of `%rsp` plus a constant, `DW_OP_stack_value`
  or `DW_OP_implicit_value` producing the return address as a value, and
  `DW_OP_convert` as an identity conversion on an otherwise trivial CFA.
- Add one FDE whose leaf sits in the last of about 4000
  `DW_CFA_advance_loc` rows, with a one-row control of the same function.
  `cache-stress` overflows a cache of many FDEs and does not search a
  long row list.
- Promote the HotSpot experiment beside `tools/run-v8.sh`. With
  `PreserveFramePointer`, demand `Chain.spin`, `middle` and `outer` from
  both backends.
- Add a CFI-less `rt_sigreturn` trampoline to `edge-loongarch64`, matching
  `edge-aarch64` and `edge-s390x-frames`.
- Replay `frame-sframe-mixed` and `frame-sframe-only` with perf's SFrame
  unwinder when the build has one, expecting `spin`, `middle` and
  `_start`. Skip the run when it does not.
- For `c-gcc-O2-fp` and `corner-gcc-O2-fp`, walk `%rbp` through the stack
  dump and require each DWARF chain to contain that walk as a
  subsequence.
- Promote the SafeStack pair in `experiments/runtime/`. Require
  `split_spin -> split_large` in the ordinary Clang build. The 96 KiB
  frame puts the return address to `split_outer` beyond the 65,528-byte
  dump. With `-fsanitize=safe-stack` the array moves to the unsafe stack.
  Require the chain to continue through `split_outer` to `main`.
- Add a stack-dump staircase next to `stack_dump` and `stack_dump_short`:
  three hand-written frames of known size, sampled with an execute
  breakpoint at the leaf. Sweep `STACK` across each return-address offset
  and require the chain to grow by exactly one frame at each threshold.
- Make `corner`'s existing `scenario_deep` (`deep(3000, iters)`)
  selectable on its own. Verify the frame size and choose a stack dump
  that cuts off the recursion. Derive the expected number of repeated
  frames from the saved stack, frame size and replay depth limit. Check
  each backend against that count and reject a spurious `main`. Add a
  shallower control that must reach `main`.
- Enable `c_shlib` and `c_signal` for `c-gcc-O2-bolt` in `tools/run.sh`.
  Recognize cold fragments such as `spin.cold.1` and `main.cold.1` when
  selecting recorded IPs and checking callers only for the BOLT binary.
  Require the signal landmarks there as well as the shared-library chain.
- Move `.debug_frame` into a supplementary file referenced by
  `.gnu_debugaltlink`, next to the `.gnu_debuglink` split cases. The
  control has the altlink target missing and must fall back to the
  remaining CFI instead of failing the replay.
- Serve a wrong debug file from `tools/debuginfod_server.py`: version B's
  file for version A's build ID, as in `tools/run-stale-buildid.sh` but
  through the debuginfod client. Compare the replays per sample with
  `tools/check_stale_buildid.py`, then replay without the server to check
  whether the wrong file persists in the build-ID cache.
- Add a divergence drift audit that records every scenario in
  `KNOWN_DIVERGENCES` and `EMPTY_CHAIN_DIVERGENCES` and reports which
  still diverge as documented, which now match ground truth, and which
  fail both the default and `--expect-current` checks because the shape
  changed.
- Add property tests for the `perf script` parser in `tools/compare.py`:
  generate sample text with a seeded random generator, using symbols and
  DSO names with nested parentheses, version suffixes, `(deleted)`,
  kernel addresses and duplicate timestamps. Parsing must not raise, must
  not drop a recorded sample, and must split symbol from DSO as
  generated.
- Check `cfi-cycle`'s `self_cycle`, `bad_ra` and `missing_cfa` as bounded
  stops. Reject repeated frames in a cycle and time out a hung replay.
  Add a control with valid CFI that must reach `main`.
- Check `perf version --build-options` for both `libunwind` and
  `libdw-dwarf-unwind` before recording or comparing. Check the replay
  binary even when `RECORD_PERF` differs or `--expect-current` allows an
  empty chain. Add an optional `perf test 'DWARF unwind'` preflight that
  requires `Ok` for both the `libdw` and `libunwind` subtests, not just
  exit code 0 (a single-backend build passes the unsplit test with 0).
- Add a function-entry breakpoint case (sampled before `push %rbp`, like
  `proepi`) to `tools/run-defer.sh` to check deferred frame-pointer
  unwinding at the start of a function against `dwarf` and plain `fp`.
- Add a small malformed-jitdump generator and `perf inject --jit`
  sanitizer check to verify rejection of truncated, unterminated, or
  out-of-bounds jitdump records without crashes or leaks.
- Check that CPython injection preserves sample keys and recorded IPs,
  as the V8 check does. Fail `--python` on dropped, extra or changed
  samples before comparing the trampoline frames.
- Add `--json` to `tools/compare.py`. Include qualifying, matched,
  missing, empty and unparsed sample counts per scenario and backend.
  Include recording losses when perf reports them.
- Add an option to compare the IPs of named callers as well as symbols
  and DSOs when replaying the same recording with both backends. Test
  two return sites in one function.
- Build and check the standalone architecture fixtures in CI with both
  GNU and LLVM toolchains where available. Use separate output directories
  so the second build cannot reuse the first toolchain's binaries.
- Add cross-ABI `exec` cases (`x86-64` and `i386`, under `m32-cases`)
  reusing `src/c/exec_replace.c` to test `thread__e_machine()`
  re-evaluation across an ABI switch.
- Add negative ELF fixtures for `tools/memcheck.py`: a `.eh_frame_hdr`
  shorter than 20 bytes at EOF and an unterminated `.gnu_debuglink`
  section.
- Sample the i386 legacy `sigreturn` landing PC at syscall entry in
  `edge-m32` (`x86_adj_sigreturn_tramp + 8 == x86_adj_rt_sigreturn_tramp`).
