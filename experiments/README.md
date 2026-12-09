# Additional perf backtrace programs

These are standalone x86-64 Linux experiments for the perf-backtrace-test-progs checkout. The CFI checks use its existing `src/cfi` code and `tools/compare.py`. Counts below are samples matching the expected callers on the tested host. Sample counts vary between recordings.

## Running

From the repository root, select a perf binary with both libunwind and libdw enabled. A private libunwind build also needs its library directory on `LD_LIBRARY_PATH`.

```sh
export REPO="$PWD"
export PERF=/absolute/path/to/perf
export OUT="$REPO/build/unwind-experiments"
"$PERF" version --build-options
cd experiments
```

Run the commands below from `experiments` or the unpacked source directory. Export `RECORD_PERF` to use a different binary for recording and jitdump injection. The register, debug-section, and HotSpot scripts keep their executables and recordings in `$OUT`. The other runners print the temporary directories containing their results. Keep the executables at their recorded paths for offline reporting.

| Experiment | Commands |
|---|---|
| Register rules | `bash register-rules/build.sh`, then `python3 check-chains.py --chain leaf,shuffle_frame,middle_frame,outer_frame,main "$OUT"/register-rules/*.data` |
| Per-function debug CFI | `bash debug-bridge/build.sh && bash debug-bridge/controls.sh`, then `python3 check-chains.py --chain leaf,bridge,outer,main "$OUT"/debug-bridge/*.data` |
| DSO identity, exec, and multiple executable segments | `bash mappings/reproduce.sh` builds and checks all seven recordings. Phase logs give raw address ranges and TIDs. |
| Foreign callbacks and SafeStack | `bash runtime/replay.sh` runs the libffi matrix and the Clang SafeStack pair. For the matching local libffi build, `LIBFFI_SRC=/path/to/libffi bash runtime/ffi-metadata.sh /path/to/replay-directory` tests the same recordings with the Win64 unwind information restored. |
| HotSpot JIT | Export `JVMTI_AGENT` with the absolute path of perf's `libperf-jvmti.so`. Run `bash hotspot/run.sh`, then `python3 check-chains.py --chain 'Chain.spin(long),Chain.middle(long),Chain.outer(long)' "$OUT"/hotspot/*/jit.data`. This uses OpenJDK 21, the `jdk.compiler` module, and perf jitdump injection. |
| Red zone and syscall restart | `bash sampling/run.sh` uses user-space execution breakpoints and child-scoped context-switch events. The restart test checks the signal context and read result independently of perf. |

## Observed results

The reporting build was perf `7.4.rc5.g1c5d9a44c58a` with native C libunwind `3dfb1000` and Ubuntu libdw 0.190. The debug-section tests were also replayed with libunwind built using `-Ddebug_frame=enabled` and perf's debug-frame feature checks enabled. Unwinder names below mean the corresponding perf reporting path.

1. **Register-rule ordering.** Two outer functions keep their canonical frame addresses in r12 and r13. The innermost bridge exchanges the registers and describes both original values with `DW_CFA_register`. Libdw recovered all five frames in 60/60 samples. Libunwind skipped the outer frame in 60/60. Recovering r13 from r12 with the other value on the stack also failed 83/83 for libunwind, while reversing the direction passed 59/59. In an isolated libunwind build, changing the register source from `new_loc[rs->reg.val[i]]` to `c->loc[rs->reg.val[i]]` in `apply_reg_state` restored 60/60 and 83/83 on the original recordings. On a fresh recording of the swap, the same change improved libunwind from 0/61 to 61/61. Stack-offset, location-expression, and value-expression controls passed in both backends.
2. **The same DSO mapped twice.** Four calls alternate between two instances of one file loaded through dlopen and dlmopen. The verifier checks the address of every hop. Across two recordings libdw matched 217/217 alternating stacks and libunwind matched 0/217. Both passed with one mapping and with copies on different inodes.
3. **Exec replaces an image under the same TID.** The two executables use the same basename and leaf PCs and require different CFA rules. Across two leader-exec recordings libdw identified the new leaf but recovered its caller in 0/249 samples. Libunwind recovered it in 249/249. Both passed after nonleader pthread exec (327/327) and with the second image launched directly (241/241).
4. **An executable has a second RX segment.** Put the same hot section at a distant virtual address with a small file offset. Libdw returned an empty user chain in 245/245 standalone samples. Libunwind recovered the expected caller in 245/245. The conventional text layout passed for both.
5. **Win64 callback through libffi on Linux.** Both backends passed direct calls, outbound-only calls, and System V callbacks. With the packaged libffi, outbound plus Win64 closure reached the process root while skipping the live host frame in 133/133 samples. Restoring only the matching Win64 assembly's `.debug_frame` recovered 133/133 for libdw and 0/133 for libunwind. The metadata replay checks the original machine code and relocations.
6. **A bridge covered only by debug CFI.** In one binary `.eh_frame` covers the leaf and its other callers, with the bridge's only FDE in `.debug_frame`. Libdw passed with the latter embedded (84/84) or in a debuglink sidecar (83/83). Libunwind missed both, including with debug-frame support enabled. It also missed the all-debug control on this setup. Both passed the all-EH variant and skipped the bridge’s caller when its debug record was removed.
7. **HotSpot frame pointers.** Compile the same three Java methods without inlining and inject JVMTI jitdump symbols. On the platform thread, enabling `PreserveFramePointer` recovered the known three Java frames in 121/121 samples for libunwind and 0/121 for libdw. A virtual thread gave 95/95 and 0/95. With the option off, both stopped at the named leaf in both runs. The generated leaf ELF had no unwind section.
8. **A saved return PC below the stack pointer.** Sampling directly when the only valid slot is at `rsp-8` recovered the caller in 0/64 for both. Sampling the same interrupted PC from a same-stack signal handler recovered 64/64. A slot at `rsp` passed 64/64 in both sampling modes.
9. **One blocked read, two saved user PCs.** The saved user IP at schedule-out is just past the syscall. The signal frame under `SA_RESTART` points back to the syscall instruction. With the EINTR control it points to the following instruction. Both backends reproduced the PCs reported by the handler's own ucontext in all 64 handler samples.
10. **SafeStack and a 96 KiB automatic array.** The ordinary build exceeded a 65,528-byte stack sample and recovered the outer caller in 0/60 samples for both backends. Compiling the same source with Clang SafeStack placed the array on the separate unsafe stack. Both backends recovered the caller in 60/60 samples.
