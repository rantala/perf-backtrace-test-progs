#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
"""Compare perf DWARF callchains unwound by libunwind and by libdw.

The same perf.data is reported twice, with unwind.style=libunwind and
unwind.style=libdw. Samples are paired by (tid, time, occurrence) and their
user space callchains are compared frame by frame, using the IP for unnamed
frames.
"""

import argparse
import collections
import contextlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# The symbol and the DSO may both contain parentheses, so the DSO is the
# last balanced parenthesized group: a space before "(" and a closing ")"
# at the end of the line. A greedy symbol then prefers the longest symbol
# that leaves a balanced DSO, keeping "... (deleted)" with the DSO.
FRAME_DSO = r"[^()]*(?:\([^()]*\)[^()]*)*"
FRAME_RE = re.compile(rf"^\s+([0-9a-f]+) (.+) \(({FRAME_DSO})\)$")
HEAD_RE = re.compile(r"^\s*(\d+)\s+([0-9.]+):")
# Symbol of a frame line that FRAME_RE does not match. Its DSO is the text
# after the instruction pointer.
UNPARSED = "<unparsed>"
UNPARSED_RE = re.compile(r"^\s+([0-9a-f]+) (.*)$")
V8_FRAME_RE = re.compile(r"^(?:\w+:)?[*~^]?(v8Spin|v8Inner|v8Outer)(?:\s|$)")
# Match only generated methods, excluding wrappers and Erlang prologues.
JIT_CHAINS = {
    "v8": (V8_FRAME_RE, ("v8Spin", "v8Inner", "v8Outer")),
    "wasmtime": (
        re.compile(r"^(wasmSpin|wasmInner|wasmOuter)$"),
        ("wasmSpin", "wasmInner", "wasmOuter"),
    ),
    "dotnet": (
        re.compile(r"^uint32 \[Workload\] Workload::(DotnetSpin|DotnetInner|DotnetOuter)\("),
        ("DotnetSpin", "DotnetInner", "DotnetOuter"),
    ),
    "julia": (
        re.compile(r"^julia_(juliaSpin|juliaInner|juliaOuter)_\d+$"),
        ("juliaSpin", "juliaInner", "juliaOuter"),
    ),
    "erlang": (
        re.compile(r"^perf_workload:(spin/2|inner/1|outer/2)$"),
        ("spin/2", "inner/1", "outer/2"),
    ),
}
GHC_FRAME_RE = re.compile(r"^Main_(?:zdw)?(ghcSpin|ghcInner|ghcOuter)_info$")
SWIFT_FRAME_RE = re.compile(r"^\$s\d+\w+?\d+(swiftSpin|swiftInner|swiftOuter)y")
OCAML_FRAME_RE = re.compile(r"^(?:caml)?Workload(?:\.|__)([a-z_]+)(?:_\d+)?$")
GO_FRAME_RE = re.compile(r"^(main\.(?:spin|stackGrow))(?:\.(?:constprop|isra)\.\d+)?$")
GO_PREEMPT_FRAME_RE = re.compile(r"^(runtime\.(?:asyncPreempt|sigtramp))\.abi0$")
CANCEL_FRAME_RE = re.compile(
    r"^(cancel_spin|CancelGuard::~CancelGuard|cancel_worker|throw_with_guard|"
    r"throw_worker)\([^)]*\)(?: \[clone [^]]+\])?$"
)
PYTHON_FRAME_RE = re.compile(r"^py::(py_spin|py_callback|py_outer):")
STRESS_FN_RE = re.compile(r"^stress_fn_\d{4,}$")
STRESS_FN_LANDMARK = "stress_fn_*"
KERNEL_START = 0xFFFF800000000000
VSYSCALL_START = 0xFFFFFFFFFF600000
VSYSCALL_END = 0xFFFFFFFFFF601000
# Outermost frames of a complete user space stack.
ROOT_RE = re.compile(
    r"^(_start|clone3?|__clone3?|start_thread|__start_context|"
    r"runtime\.goexit\S*|runtime\.rt0_go\S*|runtime\.mstart\S*)(\+0x[0-9a-f]+)?$"
)
MUSL_START_RE = re.compile(r"start(?:\+0x[0-9a-f]+)?$")
MUSL_DSO_RE = re.compile(r"(?:libc\.so|ld-musl-[\w-]+\.so\.1)$")
STYLES = ("libunwind", "libdw")
# Hits per breakpoint in run.sh and run-entry-start.sh. Other breakpoints
# (e.g. Go preemption) have no fixed hit count.
BREAKPOINT_HITS = {"proepi": 8, "lazy_plt": 8, "entry_start": 1, "entry_start_next": 1}
# Scenarios whose chain must match exactly, with no further caller allowed.
EXACT_SCENARIOS = frozenset({"stack_dump_short", "outermost", "entry_start", "entry_start_next", "alias_binding"})
# Fixed .text interval from spin to _start, checked in check_cases.py.
ALIAS_SPIN = range(0x401000, 0x401011)
# Scenarios whose expected frames are inlined, so replays need inline expansion.
INLINE_SCENARIOS = frozenset({"cpp_inlines", "dwp_mixed", "compact_debug"})
# Landmark scenarios that must sample the leaf on at least two distinct TIDs.
MULTI_THREAD_SCENARIOS = frozenset({"c_pthreads"})
# Landmark scenarios that fail when a backend misses the last landmark.
# proepi is deliberately report-only for caller recovery: neither backend
# currently recovers call_with_zero_rbp at the prologue/epilogue sites, and
# its gate is the exact breakpoint hit count in check_breakpoints().
REQUIRED_LANDMARK_SCENARIOS = frozenset({
    "plugin_lifecycle",
    "coroutine_migrate",
    "ffi_win64",
    "ffi_sysv",
    "second_rx",
    "sig_nested",
    "fp_altstack",
    "cpp_inlines",
    "dwp_mixed",
    "compact_debug",
    "cache_stress",
    "newline_dso",
    "plain_dso",
    "ifunc_lazy",
    "ifunc_eager",
    "shstk_signal",
    "x86_sa_restorer",
    "x86_sa_restorer_adj",
    "vdso_syscall",
    "c_pthreads",
})
SCENARIOS = {
    "signal_entry": (
        "spin",
        "cfi_signal_tramp",
        "sig_target_entry",
        "cfi_signal_caller",
        "main",
    ),
    "reg_ra": ("spin", "cfi_reg_ra", "main"),
    "nocfi_fp": ("spin", "riscv_nocfi_fp", "main"),
    "vec_epilogue": ("spin", "riscv_vec_epilogue", "main"),
    "c_jalr": ("spin", "riscv_c_jalr", "main"),
    "save_restore": ("spin", "riscv_save_restore", "main"),
    "millicode": ("spin", "riscv_millicode", "main"),
    "vlenb": ("spin", "riscv_vlenb", "main"),
    "zcmp": ("spin", "riscv_zcmp", "_start"),
    "zcmp_wide": ("spin", "riscv_zcmp_wide", "_start"),
    "zcmt": ("spin", "riscv_zcmt", "_start"),
    "c_jal": ("spin", "riscv_c_jal", "_start"),
    "s390_backchain": ("spin", "s390x_backchain", "_start"),
    "la_frame": ("spin", "la_frame", "_start"),
    "ppc_local": ("spin", "ppc_backchain", "ppc_entry", "_start"),
    "outermost": ("spin", "context_fn", "start_context"),
    # A process at its entry point has no caller. [rsp] holds argc. glibc's
    # CFI marks the return address undefined only after the first instruction
    # of _start: entry_start is sampled before it, entry_start_next after.
    "entry_start": ("_start",),
    "entry_start_next": ("_start",),
    "rseq_abort": ("spin", "rseq_abort", "main"),
    "tlsdesc": ("spin", "tls_touch", "main"),
    "cfi_jump": ("go", "main"),
    "reg_swap": ("leaf", "shuffle_frame", "middle_frame", "outer_frame", "main"),
    "realign_regs": (
        ("spin_32", "wrapper_32", "caller_32", "bridge", "outer", "main"),
        ("spin_64", "wrapper_64", "caller_64", "bridge", "outer", "main"),
    ),
    "fp_chain": ("leaf", "fp_third", "fp_second", "fp_first", "bridge", "outer", "main"),
    "mixed_cfi": ("leaf", "bridge", "outer", "main"),
    "c_shlib": ("spin", "shlib_cb", "lib_inner", "lib_outer", "scenario_shlib", "main"),
    # The leaf runs in run_siglongjmp after a siglongjmp out of an
    # SA_ONSTACK handler (siglongjmp) or a same-stack helper
    # (siglongjmp_same). The abandoned jmp_trigger/jmp_handler/jmp_throw
    # frames must not appear between jmp_spin and main.
    "siglongjmp": ("jmp_spin", "run_siglongjmp", "main"),
    "siglongjmp_same": ("jmp_spin", "run_siglongjmp", "main"),
    "fde_overlap": (("fde_prefix", "outer", "main"), ("fde_tail", "outer", "main")),
    "fde_nested": (
        ("fde_prefix", "outer", "main"),
        ("fde_inner", "outer", "main"),
        ("fde_tail", "outer", "main"),
    ),
    "fde_nested_tail": ("fde_tail", "outer", "main"),
    "fde_boundary": ("fde_boundary_leaf", "cfi_fde_boundary", "main"),
    "stack_dump": ("stack_dump_leaf", "cfi_stack_dump"),
    "stack_dump_short": ("stack_dump_leaf",),
    "val_offset": (
        "spin",
        "cfi_val_offset_inner",
        "cfi_val_offset_mid",
        "cfi_val_offset_outer",
        "main",
    ),
    "deref_size": ("spin", "cfi_deref_size", "main"),
    "def_cfa_after_expr": ("spin", "cfi_def_cfa_after_expr", "main"),
    "deep_state": ("spin", "cfi_deep_state", "main"),
    "expr_bra": ("spin", "cfi_expr_bra", "main"),
    "expr_addr": ("spin", "cfi_expr_addr", "main"),
    "cfa_exotic": ("spin", "cfi_cfa_exotic", "cfi_cfa_exotic_outer", "main"),
    "restore": ("spin", "cfi_restore_inner", "cfi_restore_outer", "main"),
    "loop_ok": ("spin", "cfi_expr_loop_ok", "main"),
    "skip_end": ("spin", "cfi_expr_skip_end", "main"),
    "steps_over": ("spin", "cfi_expr_steps_over", "main"),
    "stack_mid": ("spin", "cfi_expr_stack_mid", "main"),
    "eh_aug": ("spin", "cfi_eh_aug", "main"),
    "zpr_uleb": ("spin", "cfi_zpr_uleb", "main"),
    "sdata2": ("spin", "cfi_sdata2", "main"),
    "aligned": ("spin", "cfi_aligned", "main"),
    "expr_mod": ("spin", "cfi_expr_mod", "main"),
    "code_align": ("spin", "cfi_code_align", "main"),
    "ra_column": ("spin", "cfi_ra_column", "main"),
    "data_align": ("spin", "cfi_data_align_inner", "cfi_data_align_outer", "main"),
    "uretprobe": ("spin", "uprobe_mid", "uprobe_outer", "main"),
    "apx_ra": ("spin", "apx_ra", "main"),
    "apx_cfa": ("spin", "apx_cfa", "main"),
    "shstk_control": ("spin", "shstk_control", "main"),
    "shstk_ra": ("spin", "shstk_ra", "main"),
    "uprobe_entry": ("uprobe_target", "uprobe_loop", "main"),
    "cie_v3": ("spin", "cfi_cie_v3", "main"),
    "extended": ("spin", "cfi_extended_inner", "cfi_extended_outer", "main"),
    "unaligned_cfa": ("spin", "cfi_unaligned_cfa", "main"),
    "expr_rip": ("spin", "cfi_expr_rip", "main"),
    "val_expr_rip": ("spin", "cfi_val_expr_rip", "main"),
    "val_expr_reg": ("spin", "cfi_val_expr_reg", "cfi_val_expr_reg_outer", "main"),
    "val_expr_reg_opreg": (
        "spin",
        "cfi_val_expr_reg_opreg",
        "cfi_val_expr_reg_opreg_outer",
        "main",
    ),
    "reg_chain": (
        "spin",
        "cfi_reg_chain_inner",
        "cfi_reg_chain_mid",
        "cfi_reg_chain_outer",
        "main",
    ),
    "noreturn_end": ("noreturn_spin", "noreturn_caller", "main"),
    "unwind_backtrace": ("spin", "bt_callback", "_Unwind_Backtrace", "bt_outer", "main"),
    "unwind_search": (
        "spin",
        "search_personality",
        "_Unwind_RaiseException",
        "raise_inner",
        "personality_frame",
        "raise_outer",
        "main",
    ),
    "ebp_zero_outer": (
        "spin",
        "x86_ebp_zero_outer",
        "x86_ebp_zero_caller",
        "scenario_ebp_zero_outer",
        "main",
    ),
    "datarel": ("spin", "datarel_frame", "main"),
    "ehabi_vsave": ("spin", "ehabi_vsave", "main"),
    "ehabi_fstmfdx": ("spin", "ehabi_fstmfdx", "main"),
    "ehabi_setfp": ("spin", "ehabi_setfp", "main"),
    "ehabi_bigpad": ("spin", "ehabi_bigpad", "main"),
    "ehabi_long": ("spin", "ehabi_long", "main"),
    "ehabi_generic": ("spin", "ehabi_generic", "main"),
    "ppc_savegpr": (
        ("spin", "ppc_save_frame", "ppc_save_loop", "_start"),
        ("_savegpr0_29", "ppc_save_frame", "ppc_save_loop", "_start"),
        ("_restgpr0_29", "ppc_save_loop", "_start"),
    ),
    "s390_sigreturn": (
        ("spin_rt", "s390x_rt_handler", "s390x_rt_sigreturn_tramp", "s390x_sig_loop", "_start"),
        ("spin_legacy", "s390x_legacy_handler", "s390x_sigreturn_tramp", "s390x_sig_loop", "_start"),
    ),
    "s390_packed": ("spin", "s390x_packed", "_start"),
    "zicfiss": ("spin", "riscv_zicfiss", "_start"),
    "sme_vg": ("spin", "sme_switch", "sme_sve_frame", "_start"),
    "pc_thunk": ("__x86.get_pc_thunk.si", "x86_thunk_loop", "scenario_pc_thunk", "main"),
    "pc_thunk_nocfi": ("x86_nocfi_pc_thunk", "x86_nocfi_thunk_loop", "scenario_pc_thunk_nocfi", "main"),
    "pcrel": ("spin", "pcrel_frame", "main"),
    "pcrel_sleb": ("spin", "pcrel_sleb_frame", "main"),
    "pcrel_sdata4": ("spin", "pcrel_sdata4_frame", "main"),
    "setloc_debugframe": ("spin", "setloc_bridge", "setloc_outer", "main"),
    "sized_aug": ("spin", "sized_aug_inner", "sized_aug_outer", "main"),
    "lazy_plt": ("nocfi_lazy_plt_stub", "call_with_zero_rbp", "scenario_lazy_plt", "main"),
    "exec_after": ("exec_leaf", "exec_mid", "exec_outer", "main"),
    "alias_binding": ("spin", "middle", "_start"),
    "frame_lld": ("spin", "middle", "_start"),
    "jit_fp": ("spin", "[unknown]", "scenario_jit_fp", "main"),
    "jit_nofp": ("spin", "[unknown]"),
    "noncontig_dso": ("noncontig_far_leaf", "noncontig_cb", "noncontig_outer", "main"),
    "dso_reuse": (
        ("reuse_spin_a", "reuse_entry_a", "run_phase", "main"),
        ("reuse_spin_b", "reuse_entry_b", "run_phase", "main"),
    ),
}
IFUNC_RESOLVER = ("ifunc_target", "ifunc_resolver", "ifunc_resolver (inlined)")
PLUGIN_CHAIN = ("spin", "dl_cb", "plugin_run", "scenario_newline_dso", "main")
LANDMARK_SCENARIOS = {
    "second_rx": ("phase_b_leaf", "after_main_caller", "main"),
    # The IFUNC symbol's value is its resolver's address, so perf names the
    # resolver frame ifunc_target, or after its DWARF name with inline
    # expansion. A tuple lists the accepted spellings of one landmark.
    "ifunc_lazy": ("ifunc_spin", IFUNC_RESOLVER, "ifunc_user_entry", "ifunc_round", "main"),
    "ifunc_eager": ("ifunc_spin", IFUNC_RESOLVER, "ifunc_round", "main"),
    "sig_nested": ("sig_nested_spin", "sig_handler_b", "sig_handler_a", "sig_nested_outer", "main"),
    "fp_altstack": ("alt_spin", "high_bridge", "mid_caller"),
    "cpp_inlines": (
        "inline_leaf(unsigned long)",
        "inline_lv4(unsigned long)",
        "inline_lv3(unsigned long)",
        "inline_lv2(unsigned long)",
        "inline_lv1(unsigned long)",
        "inline_outer(unsigned long)",
        "main",
    ),
    "dwp_mixed": (
        "dwp_leaf",
        "dwp_inline_inner",
        "dwp_inline_outer",
        "dwp_clang_caller",
        "main",
    ),
    "compact_debug": (
        "compact_leaf",
        "compact_v4_inner",
        "compact_v4_outer",
        "compact_v4_caller",
        "compact_main_inner",
        "compact_main_outer",
        "main",
    ),
    "sa_restorer": ("spin", "sa_sig_handler", "nocfi_rt_sigreturn", "scenario_sa_restorer", "main"),
    "x86_sa_restorer": (
        ("x86_rt_spin", "x86_rt_sig_handler", "x86_rt_sigreturn_tramp", "scenario_sa_restorer", "main"),
        ("x86_legacy_spin", "x86_legacy_sig_handler", "x86_sigreturn_tramp", "scenario_sa_restorer", "main"),
    ),
    "x86_sa_restorer_adj": (
        ("x86_adj_rt_spin", "x86_adj_rt_sig_handler", "x86_adj_rt_sigreturn_tramp", "scenario_sa_restorer_adj", "main"),
        ("x86_adj_legacy_spin", "x86_adj_legacy_sig_handler", "x86_adj_sigreturn_tramp", "scenario_sa_restorer_adj", "main"),
    ),
    "proepi": (
        ("nocfi_pro_mid", "call_with_zero_rbp", "scenario_proepi", "main"),
        ("nocfi_epi_add", "call_with_zero_rbp", "scenario_proepi", "main"),
        ("nocfi_epi_pop", "call_with_zero_rbp", "scenario_proepi", "main"),
    ),
    "vsyscall": ("[unknown]", "call_vsyscall_zero_rbp", "scenario_vsyscall", "main"),
    "newline_dso": PLUGIN_CHAIN,
    "plain_dso": PLUGIN_CHAIN,
    "cache_stress": ("stress_leaf", STRESS_FN_LANDMARK, "stress_dispatch", "main"),
    "ffi_win64": ("ffi_spin", "ffi_handler", "ms_host", "matrix_outer", "main"),
    "ffi_sysv": ("ffi_spin", "ffi_handler", "sysv_host", "matrix_outer", "main"),
    "ghc_stack": ("ghcSpin", "ghcInner", "ghcOuter"),
    "swift_async": ("swiftSpin", "swiftInner", "swift_job_run"),
    "ocaml_effect": ("ocaml_spin", "effect_body", "resume_effect", "scenario_effect"),
    "ocaml_callback": ("ocaml_spin", "callback_body", "ocaml_call_back", "scenario_callback"),
    "c_signal": ("spin", "sig_handler", "scenario_signal", "main"),
    "shstk_signal": ("spin", "shstk_handler", "shstk_signal", "main"),
    "vdso_syscall": ("__kernel_vsyscall", "syscall", "scenario_vdso_syscall", "main"),
    "c_pthread": ("spin", "thread_fn"),
    "c_pthreads": ("spin", "thread_fn"),
    "go_stackgrow": ("main.spin", "main.stackGrow", "__morestack"),
    "go_preempt": (
        (
            "runtime.asyncPreempt2",
            "runtime.asyncPreempt",
            "main.preemptSpin",
            "main.preemptWorker",
            "main.main.func1",
        ),
        (
            "runtime.doSigPreempt",
            "runtime.sighandler",
            "runtime.sigtrampgo",
            "runtime.sigtramp",
            "main.preemptSpin",
        ),
    ),
    "pthread_cancel": ("cancel_spin", "CancelGuard::~CancelGuard", "cancel_worker"),
    "pthread_throw": ("cancel_spin", "CancelGuard::~CancelGuard", "throw_with_guard", "throw_worker"),
    "audit_lazy": ("audit_plt_spin", "la_x86_64_gnu_pltenter", "audit_call", "main"),
    "audit_eager": ("audit_target", "audit_call", "main"),
    "plugin_lifecycle": (("plugin_ctor", "plugin_load"), ("plugin_dtor", "plugin_unload")),
    "coroutine_migrate": ("spin(unsigned long)", "coro_resume", "coro_thread"),
    "fault_ill": ("fault_spin", "fault_handler", "fault_ill_target", "fault_caller", "main"),
    "fault_segv": ("fault_spin", "fault_handler", "fault_segv_target", "fault_caller", "main"),
    "fault_trap": ("fault_spin", "fault_handler", "fault_trap_target", "fault_caller", "main"),
    # Report two sampled leaves of the same chain separately.
    "skid": (
        ("skid_leaf", "skid_loop", "skid_outer", "main"),
        ("skid_loop", "skid_outer", "main"),
    ),
    "nofile_file": ("nofile_spin", "nofile_mid", "nofile_file", "main"),
    "nofile_remap_mremap": ("nofile_spin", "nofile_mid", "nofile_remap_mremap", "main"),
    "nofile_remap_fixed": ("nofile_spin", "nofile_mid", "nofile_remap_fixed", "main"),
    "nofile_memfd_dso": ("nofile_spin", "nofile_cb_call", "nofile_memfd_dso", "main"),
    "nofile_memfd_exec": ("nofile_spin", "nofile_mid", "nofile_exec_child", "main"),
    "nofile_memfd_exec_newid": ("nofile_spin", "nofile_mid", "nofile_exec_child", "main"),
    "pac_leaf": ("pac_leaf", "pac_spin", "lib_inner", "lib_outer", "pac_cross_dso", "main"),
}
# Scenarios that intentionally exceed unwinder safety limits or terminate at
# a user-context root: each backend must keep the sample present and stop at
# or within the allowed frames without fabricating extra callers.
BOUNDED_STOP_SCENARIOS = {
    "stack_over": ("spin", "cfi_expr_stack_over"),
    "div_zero": ("spin", "cfi_expr_div_zero"),
    "mod_zero": ("spin", "cfi_expr_mod_zero"),
    "swapcontext": ("ctx_spin", "ctx_entry", ("__start_context", "[unknown]")),
}
# Frames each backend must recover before it stops (default 1, the leaf).
# The invalid rule belongs to the second frame, which the leaf's CFI reaches.
BOUNDED_STOP_MIN_FRAMES = {"swapcontext": 2, "div_zero": 2, "mod_zero": 2}
# Bounded-stop scenarios in which libunwind currently drops the whole chain
# (allowed only with --expect-current).
EMPTY_CHAIN_DIVERGENCES = ("stack_over", "div_zero", "mod_zero")
# Optional per-backend expected chains when running with --expect-current to
# verify documented current-backend divergences (default mode requires the full
# ground-truth chain from both backends so fixes are detected immediately).
KNOWN_DIVERGENCES = {
    "skip_end": {"libdw": ("spin", "cfi_expr_skip_end")},
    "steps_over": {"libdw": ("spin", "cfi_expr_steps_over")},
    "stack_mid": {"libunwind": ()},
    "zpr_uleb": {"libunwind": ("spin", "cfi_zpr_uleb"), "libdw": ("spin", "cfi_zpr_uleb")},
    "ebp_zero_outer": {"libdw": ("spin", "x86_ebp_zero_outer")},
    "ppc_local": {"libdw": ("spin", "ppc_backchain", "ppc_backchain", "ppc_entry", "_start")},
    "noncontig_dso": {"libdw": ("noncontig_far_leaf",)},
    "jit_fp": {"libdw": ("spin",)},
    "jit_nofp": {"libdw": ("spin",)},
    # Only phase B stops early. Phase A can have startup frames after main.
    "dso_reuse": {"libdw": {"reuse_spin_b": ("reuse_spin_b", "reuse_entry_b")}},
    "val_expr_reg_opreg": {"libunwind": ()},
    "reg_chain": {"libunwind": ()},
    "pcrel_sleb": {"libunwind": ()},
    # libdw follows the startup CFI and reports argc as a return address.
    "entry_start": {"libdw": ("_start", "[unknown]")},
}


ANON_DSO_RE = re.compile(r"^(?://anon|\[anon\]|/tmp/perf-\d+\.map)$")
ANON_FRAME_POSITIONS = {"jit_fp": (1,), "jit_nofp": (1,)}
UNWIND_ERR_RE = re.compile(r"dwarf unwinding not built into perf|Unknown unwind style:")


def check_unwind_stderr(stderr, context):
    """Raise RuntimeError if perf reported an unavailable or unknown unwind style."""
    for line in stderr.splitlines():
        if UNWIND_ERR_RE.search(line):
            raise RuntimeError(f"{context}: {line.strip()}")


def warn_lost(data, stderr, seen=None):
    """Report perf's loss notices once across repeated replays of a file."""
    for line in stderr.splitlines():
        if not re.search(r"\blost\b", line, re.I):
            continue
        if seen is not None:
            if (data, line) in seen:
                continue
            seen.add((data, line))
        print(f"{data}: {line.strip()}", file=sys.stderr)


def perf_script(
    perf, data, style=None, *, keep_ip=False, symfs=None, buildid_dir=None, no_inline=False,
    seen_losses=None, lazy_symbols=False, symoff=False,
):
    cmd = [perf]
    if buildid_dir:
        cmd.extend(["--buildid-dir", buildid_dir])
    cmd.extend(["script", "--ns"])
    if lazy_symbols:
        cmd.append("--lazy-load-symbols")
    if no_inline:
        cmd.append("--no-inline")
    if symfs:
        cmd.extend(["--symfs", symfs])
    fields = "tid,time,ip,sym,symoff,dso" if symoff else "tid,time,ip,sym,dso"
    cmd.extend(["-i", data, "-F", fields])
    # Ignore the user's perfconfig, as the styled runs below do.
    env = dict(os.environ, DEBUGINFOD_URLS="", PERF_CONFIG=os.devnull)
    config = (
        tempfile.NamedTemporaryFile("w", suffix=".perfconfig")
        if style
        else contextlib.nullcontext()
    )
    with config as cfg:
        if cfg is not None:
            cfg.write(f"[unwind]\n\tstyle = {style}\n")
            cfg.flush()
            env["PERF_CONFIG"] = cfg.name
        else:
            cmd.append("--hide-call-graph")
        # Warm the caches before timing each unwinder.
        for _ in range(2 if style else 1):
            start = time.monotonic()
            out = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
            elapsed = time.monotonic() - start
            if out.returncode:
                report = style or "sample IPs"
                raise RuntimeError(f"perf script ({report}) failed:\n{out.stderr[-2000:]}")
            if style:
                check_unwind_stderr(out.stderr, f"perf script ({style})")
            warn_lost(data, out.stderr, seen_losses)
    return parse(out.stdout, keep_ip=keep_ip), elapsed


def parse(text, *, keep_ip=False, strict=False):
    samples = {}
    occurrences = collections.Counter()
    frames = None
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        m = HEAD_RE.match(line)
        if m:
            key = m.groups()
            frames = []
            samples[(*key, occurrences[key])] = frames
            occurrences[key] += 1
            line = line[m.end():]
            if not line.strip():
                continue
        fields = None
        m = FRAME_RE.match(line)
        if not m and UNPARSED_RE.match(line) and " (" in line:
            # perf prints embedded newlines in filenames literally. Only
            # consume a continuation if it completes the DSO before the
            # next frame, blank separator or sample header.
            for end in range(index, len(lines)):
                tail = lines[end]
                if not tail.strip() or HEAD_RE.match(tail) or UNPARSED_RE.match(tail):
                    break
                if tail.endswith(")"):
                    m = FRAME_RE.match(line + "\n" + "\n".join(lines[index:end + 1]))
                    if m:
                        index = end + 1
                        break
        if m:
            fields = m.groups()
        elif not strict and (m := UNPARSED_RE.match(line)):
            # Keep a frame whose symbol and DSO cannot be told apart, with
            # its IP, instead of closing the chain up around it.
            fields = (m[1], UNPARSED, m[2])
        if fields and frames is not None:
            pc, symbol, dso = fields
            ip = int(pc, 16)
            if ip < KERNEL_START or VSYSCALL_START <= ip < VSYSCALL_END:
                unnamed = symbol in ("[unknown]", UNPARSED)
                frames.append((symbol, dso, ip if keep_ip or unnamed else None))
            continue
        if not line.strip():
            frames = None
        elif strict:
            raise ValueError(f"unrecognized perf script output: {line!r}")
    return samples


def count_unparsed(samples):
    return sum(frame[0] == UNPARSED for chain in samples.values() for frame in chain)


def fmt(frame, show_dso=False):
    sym, dso, ip = frame
    if not show_dso:
        dso = os.path.basename(dso)
    if ip is not None:
        return f"{sym} {ip:#x} [{dso}]"
    return f"{sym} [{dso}]" if show_dso else sym


def complete(chain):
    if not chain:
        return False
    symbol, dso, _ = chain[-1]
    return ROOT_RE.fullmatch(symbol) is not None or (
        MUSL_START_RE.fullmatch(symbol) is not None
        and MUSL_DSO_RE.fullmatch(os.path.basename(dso)) is not None
    )


def classify(lu, dw):
    """Return (kind, depth) for a pair of chains, innermost frame first."""
    if lu == dw:
        return "same", None
    n = min(len(lu), len(dw))
    for i in range(n):
        if lu[i] != dw[i]:
            return "diverge", i
    return ("libunwind shorter" if len(lu) < len(dw) else "libdw shorter"), n


def scenario_sample_keys(scenario, sampled, leaf):
    # The symbol itself is under test for aliases, including unknown names.
    if scenario == "alias_binding":
        return sorted(k for k, chain in sampled.items() if chain and chain[0][2] in ALIAS_SPIN)
    return sorted(k for k, chain in sampled.items() if chain and chain[0][0] == leaf)


def check_scenario(
    name, style, samples, keys, expected, *, exact=False, leaf=None, allow_prefix=False,
    anon_positions=(),
):
    # leaf names the sampled function when expected is an empty override.
    if not keys:
        print(f"{name} {style}: no samples in {leaf or expected[0]}")
        return False

    check_anon = tuple(
        pos for pos in anon_positions if pos < len(expected) and expected[pos] == "[unknown]"
    )
    matched = 0
    stopped = 0
    missing = 0
    example = None
    for key in keys:
        if key not in samples:
            missing += 1
            continue
        chain = samples[key]
        prefix = tuple(frame[0] for frame in (chain if exact else chain[: len(expected)]))
        anon_ok = all(
            pos < len(chain) and ANON_DSO_RE.match(chain[pos][1]) is not None
            for pos in check_anon
        )
        if prefix == expected and anon_ok:
            matched += 1
        elif allow_prefix and prefix == expected[:1] and all(
            ANON_DSO_RE.match(chain[pos][1]) is not None
            for pos in check_anon if pos < len(prefix)
        ):
            # Only the pinned leaf-only stop counts: a .debug_frame-only
            # build without libunwind support stops at spin, it does not
            # recover a partial caller chain.
            stopped += 1
        elif example is None:
            example = chain
    extra = f", {stopped} stopped early" if stopped else ""
    print(f"{name} {style}: {matched}/{len(keys)} chains matched{extra}")
    if missing:
        print(f"  missing {missing} sample(s) from {style} output")
    if example is not None:
        print(f"  expected: {' < '.join(expected)}")
        print(f"  observed: {' < '.join(fmt(frame, show_dso=bool(check_anon)) for frame in example) or '<empty>'}")
    return matched + stopped == len(keys)


def landmark_function(frame):
    symbol, dso, _ = frame
    match = (
        GHC_FRAME_RE.match(symbol)
        or SWIFT_FRAME_RE.match(symbol)
        or OCAML_FRAME_RE.match(symbol)
        or GO_FRAME_RE.match(symbol)
        or GO_PREEMPT_FRAME_RE.match(symbol)
        or CANCEL_FRAME_RE.match(symbol)
    )
    if not match and os.path.basename(dso).startswith("jitted-"):
        match = PYTHON_FRAME_RE.match(symbol)
    if not match and STRESS_FN_RE.match(symbol):
        return STRESS_FN_LANDMARK
    if not match and symbol == STRESS_FN_LANDMARK:
        return None
    return match[1] if match else symbol


def expected_chains(chains):
    return chains if isinstance(chains[0], tuple) else (chains,)


def check_breakpoints(name, scenario, sampled):
    if scenario not in BREAKPOINT_HITS:
        return True
    expected = SCENARIOS.get(scenario) or LANDMARK_SCENARIOS[scenario]
    wanted = {chain[0]: BREAKPOINT_HITS[scenario] for chain in expected_chains(expected)}
    hits = collections.Counter(chain[0][0] if chain else "<empty>" for chain in sampled.values())
    ok = True
    for leaf in sorted(wanted.keys() | hits.keys()):
        count = wanted.get(leaf, 0)
        if hits[leaf] != count:
            print(f"{name}: {leaf} breakpoint hits: expected {count}, got {hits[leaf]}")
            ok = False
    return ok


def report_landmarks(
    name, reports, sampled, expected, *, required=False, optional_providers=(),
):
    leaf, *landmarks = expected
    keys = {
        key
        for key, chain in sampled.items()
        if chain and landmark_function(chain[0]) == leaf
    }
    if not keys:
        print(f"{name}: no samples in {leaf}")
        return False

    print(f"{name}: {len(keys)} sample(s) in {leaf}")
    ok = True
    for style, (samples, _) in reports.items():
        reached = [0] * len(landmarks)
        matched_leaf = 0
        missing = 0
        roots = 0
        for key in keys:
            if key not in samples:
                missing += 1
                continue
            frames = samples[key]
            chain = map(landmark_function, frames)
            if next(chain, None) != leaf:
                continue
            matched_leaf += 1
            roots += complete(frames)
            for index, landmark in enumerate(landmarks):
                names = landmark if isinstance(landmark, tuple) else (landmark,)
                if not any(function in names for function in chain):
                    break
                reached[index] += 1
        if landmarks:
            counts = ", ".join(
                f"{'/'.join(landmark) if isinstance(landmark, tuple) else landmark} {count}/{len(keys)}"
                for landmark, count in zip(landmarks, reached)
            )
        else:
            counts = f"leaf {matched_leaf}/{len(keys)}"
        print(f"  {style}: {counts}, stack root {roots}/{len(keys)}")
        if required and missing:
            print(f"  {style}: missing {missing} sample(s)")
            ok = False
        if required and style not in optional_providers and (reached[-1] if landmarks else matched_leaf) != len(keys):
            ok = False
    return ok


MMAP2_BUILDID_RE = re.compile(
    r"PERF_RECORD_MMAP2\s+\S+:\s+\[[^\]]*<([0-9a-fA-F]+)>[^\]]*\]:\s+\S+\s+(.+)$"
)


def load_symbol_map(path):
    """Load a pre-strip JSON symbol map generated by tools/sstrip.py --write-symmap."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: symbol map must be a JSON object")
    dso = raw.get("dso")
    bid = raw.get("build_id")
    syms_raw = raw.get("symbols")
    if not isinstance(dso, str) or not dso:
        raise ValueError(f"{path}: symbol map missing dso name")
    if not isinstance(bid, str) or not re.fullmatch(r"[0-9a-fA-F]{16,}", bid) or len(bid) % 2 != 0:
        raise ValueError(f"{path}: symbol map has invalid build_id {bid!r}")
    if not isinstance(syms_raw, dict) or not syms_raw:
        raise ValueError(f"{path}: symbol map missing symbols")
    symbols = {}
    for sym, bounds in syms_raw.items():
        if (
            not isinstance(sym, str)
            or not sym
            or not isinstance(bounds, list)
            or len(bounds) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in bounds)
            or not (0 < bounds[0] < bounds[1])
        ):
            raise ValueError(f"{path}: invalid symbol range for {sym!r}: {bounds!r}")
        symbols[sym] = (bounds[0], bounds[1])
    ordered = sorted((lo, hi, sym) for sym, (lo, hi) in symbols.items())
    for (prev_lo, prev_hi, prev_sym), (cur_lo, cur_hi, cur_sym) in zip(ordered, ordered[1:]):
        if prev_hi > cur_lo:
            raise ValueError(
                f"{path}: overlapping symbol ranges for {prev_sym!r} [{prev_lo:#x}, {prev_hi:#x}) "
                f"and {cur_sym!r} [{cur_lo:#x}, {cur_hi:#x})"
            )
    return {"dso": dso, "build_id": bid.lower(), "symbols": symbols}


def recorded_build_id_for_dso(perf, data, dso_name):
    """Return a build ID for dso_name strictly from recorded perf.data metadata."""
    env = dict(os.environ, LC_ALL="C", DEBUGINFOD_URLS="", PERF_CONFIG=os.devnull)
    cmd = [perf, "script", "-D", "-i", str(data)]
    mmap_ids = set()
    with tempfile.TemporaryFile() as stderr_f:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=stderr_f, env=env) as proc:
            for raw_line in proc.stdout:
                if b"PERF_RECORD_MMAP2" not in raw_line:
                    continue
                match = MMAP2_BUILDID_RE.search(raw_line.decode("utf-8", errors="replace").rstrip("\r\n"))
                if match:
                    path = match[2].strip()
                    if path == dso_name or os.path.basename(path) == dso_name:
                        mmap_ids.add(match[1].lower())
        if proc.returncode:
            stderr_f.seek(0)
            err_text = stderr_f.read().decode("utf-8", errors="replace")[-2000:]
            raise RuntimeError(f"perf script -D failed ({proc.returncode}):\n{err_text}")
    if mmap_ids:
        if len(mmap_ids) != 1:
            raise ValueError(f"{data}: multiple recorded MMAP2 build IDs for {dso_name}: {sorted(mmap_ids)}")
        return next(iter(mmap_ids))

    header = subprocess.check_output(
        [perf, "report", "--header-only", "-I", "-i", str(data)], env=env, text=True,
    )
    if re.search(r"^# missing features:.*\bBUILD_ID\b", header, re.M):
        raise ValueError(f"{data}: no recorded build ID for {dso_name}")

    out = subprocess.check_output([perf, "buildid-list", "-i", str(data)], env=env, text=True)
    ids = []
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and (parts[1] == dso_name or os.path.basename(parts[1]) == dso_name):
            ids.append(parts[0].lower())
    if len(ids) != 1 or not ids[0]:
        raise ValueError(f"{data}: expected one recorded build ID for {dso_name}, found {ids!r}")
    return ids[0]


def apply_symbol_maps(samples, symbol_maps, *, keep_ip=False):
    """Resolve [unknown] frames matching a pre-strip symbol map."""
    if not symbol_maps:
        return samples
    by_dso = {m["dso"]: m["symbols"] for m in symbol_maps}
    for chain in samples.values():
        for i, (sym, dso, ip) in enumerate(chain):
            if sym != "[unknown]" or ip is None:
                continue
            table = by_dso.get(os.path.basename(dso))
            if not table:
                continue
            for name, (lo, hi) in table.items():
                if lo <= ip < hi:
                    chain[i] = (name, dso, ip if keep_ip else None)
                    break
    return samples


def check_scenario_reports(
    name,
    scenario,
    sampled,
    reports,
    *,
    expect_current=False,
    allow_libunwind_prefix=False,
    optional_providers=(),
    require_all_landmarks=False,
):
    """Validate breakpoint, exact, landmark, and bounded-stop scenarios across replays.

    optional_providers excuses chain-recovery failures, never missing sample keys.
    """
    checks_ok = True
    if scenario in BREAKPOINT_HITS:
        checks_ok &= check_breakpoints(name, scenario, sampled)
        for style, (samples, _) in reports.items():
            if sampled.keys() != samples.keys():
                missing = len(sampled.keys() - samples.keys())
                extra = len(samples.keys() - sampled.keys())
                print(f"{name} {style}: {missing} missing, {extra} extra breakpoint samples")
                checks_ok = False
    if scenario in SCENARIOS:
        chains = expected_chains(SCENARIOS[scenario])
        for idx_c, expected in enumerate(chains):
            scenario_keys = scenario_sample_keys(scenario, sampled, expected[0])
            label = f"{name} {expected[0]}" if len(chains) > 1 else name
            for style, (samples, _) in reports.items():
                style_expected = expected
                style_exact = scenario in EXACT_SCENARIOS
                if expect_current:
                    override = KNOWN_DIVERGENCES.get(scenario, {}).get(style)
                    if isinstance(override, dict):
                        override = override.get(expected[0])
                    elif override is not None and override and isinstance(override[0], tuple):
                        # Tuple-of-tuples: one expected chain per
                        # scenario chain, in SCENARIOS order.
                        override = override[idx_c] if idx_c < len(override) else None
                    if override is not None:
                        style_exact = True
                        style_expected = override
                passed = check_scenario(
                    label, style, samples, scenario_keys, style_expected,
                    exact=style_exact, leaf=expected[0],
                    allow_prefix=allow_libunwind_prefix and style == "libunwind",
                    anon_positions=ANON_FRAME_POSITIONS.get(scenario, ()),
                )
                missing = any(key not in samples for key in scenario_keys)
                if missing or (not passed and style not in optional_providers):
                    checks_ok = False
    if scenario in LANDMARK_SCENARIOS:
        required = require_all_landmarks or scenario in REQUIRED_LANDMARK_SCENARIOS
        for expected in expected_chains(LANDMARK_SCENARIOS[scenario]):
            if not report_landmarks(
                name, reports, sampled, expected,
                required=required, optional_providers=optional_providers,
            ):
                checks_ok = False
            if scenario in MULTI_THREAD_SCENARIOS:
                tids = {
                    key[0] for key, chain in sampled.items()
                    if chain and landmark_function(chain[0]) == expected[0]
                }
                print(f"{name}: {len(tids)} worker TID(s) sampled")
                if len(tids) < 2:
                    print(f"{name}: expected samples from at least 2 worker TIDs")
                    checks_ok = False
    if scenario in BOUNDED_STOP_SCENARIOS:
        allowed_spec = BOUNDED_STOP_SCENARIOS[scenario]
        leaf_spec = allowed_spec[0]
        leaf_names = leaf_spec if isinstance(leaf_spec, tuple) else (leaf_spec,)
        leaf_label = "/".join(leaf_names)
        scenario_keys = sorted(
            key for key, chain in sampled.items() if chain and chain[0][0] in leaf_names
        )
        for style, (samples, _) in reports.items():
            if not scenario_keys:
                print(f"{name} {style}: no samples in {leaf_label}")
                checks_ok = False
                continue
            allow_empty = (
                scenario in EMPTY_CHAIN_DIVERGENCES and expect_current and style == "libunwind"
            )
            require_min = BOUNDED_STOP_MIN_FRAMES.get(scenario, 1)
            bounded = 0
            empty_cnt = 0
            missing = 0
            bad = None
            for key in scenario_keys:
                if key not in samples:
                    missing += 1
                    continue
                syms = tuple(frame[0] for frame in samples[key])
                if not syms:
                    empty_cnt += 1
                matches = (not syms and allow_empty) or (
                    require_min <= len(syms) <= len(allowed_spec)
                    and all(
                        (sym in exp if isinstance(exp, tuple) else sym == exp)
                        for sym, exp in zip(syms, allowed_spec)
                    )
                )
                if matches:
                    bounded += 1
                elif bad is None:
                    bad = syms
            extra = f" ({empty_cnt} empty)" if empty_cnt else ""
            print(f"{name} {style}: {bounded}/{len(scenario_keys)} samples stopped cleanly{extra}")
            if missing:
                print(f"  missing {missing} sample(s) from {style} output")
                checks_ok = False
            if bad is not None:
                fmt_spec = " < ".join("/".join(e) if isinstance(e, tuple) else e for e in allowed_spec)
                print(f"  allowed prefix: {fmt_spec}")
                print(f"  observed: {' < '.join(bad) or '<empty>'}")
                if style not in optional_providers:
                    checks_ok = False
    return checks_ok


def jit_function(frame, pattern):
    symbol, dso, _ = frame
    if not os.path.basename(dso).startswith("jitted-"):
        return None
    match = pattern.match(symbol)
    return match[1] if match else None


def report_jit(runtime, raw_ips, injected_ips, raw, injected):
    # An unwinder can drop the entire chain. Select samples independently
    # from perf script --hide-call-graph and count empty chains as misses.
    pattern, expected = JIT_CHAINS[runtime]
    label = "V8" if runtime == "v8" else runtime
    # Check the whole recording first. Selecting only surviving JIT leaves
    # would let a truncated injection inflate the recovery rates.
    if raw_ips.keys() != injected_ips.keys():
        missing = len(raw_ips.keys() - injected_ips.keys())
        extra = len(injected_ips.keys() - raw_ips.keys())
        print(f"{label}: injected recording has {missing} missing and {extra} extra samples")
        return False
    for key, chain in raw_ips.items():
        other = injected_ips[key]
        if not chain or not other or chain[0][2] != other[0][2]:
            print(f"{label}: missing or mismatched sample IP at {key}")
            return False
    hits = {
        key
        for key, chain in injected_ips.items()
        if jit_function(chain[0], pattern) == expected[0]
    }
    if not hits:
        print(f"{label}: no samples in injected {expected[0]}")
        return False

    count = len(hits)
    print(f"{label}: {count} sample(s) in {expected[0]}")
    if any(jit_function(raw_ips[k][0], pattern) for k in hits):
        print(f"{label}: raw recording already contains injected workload symbols")
        return False
    paired = True
    for style, (samples, _) in injected.items():
        raw_samples, _ = raw.get(style, ({}, 0))
        if not hits <= raw_samples.keys() or not hits <= samples.keys():
            print(f"  {style}: missing samples in raw or injected report")
            paired = False
            continue
        mean = sum(len(raw_samples[key]) for key in hits) / count
        leaves = inner = outer = 0
        for key in hits:
            names = tuple(jit_function(frame, pattern) for frame in samples[key][:3])
            leaves += names[:1] == expected[:1]
            inner += names[:2] == expected[:2]
            outer += names == expected
        print(
            f"  {style}: raw depth {mean:.1f}, inner {inner}/{count}, outer {outer}/{count}, "
            f"leaf {leaves}/{count}"
        )
    return paired


BASELINE_MIN_METRICS = ("same_pct", "complete_lu_pct", "complete_dw_pct")
BASELINE_MAX_METRICS = (
    "lu_lt_dw_pct",
    "dw_lt_lu_pct",
    "diverge_pct",
    "unknown_lu_pct",
    "unknown_dw_pct",
)


def row_summary(row):
    """Build a JSON-serializable summary record from one comparison row."""
    n = row["n"]
    kinds = row["kinds"]
    return {
        "samples": row["n"],
        "same_pct": 100.0 * kinds["same"] / n,
        "lu_lt_dw_pct": 100.0 * kinds["libunwind shorter"] / n,
        "dw_lt_lu_pct": 100.0 * kinds["libdw shorter"] / n,
        "diverge_pct": 100.0 * kinds["diverge"] / n,
        "complete_lu_pct": 100.0 * row["done"]["libunwind"] / n,
        "complete_dw_pct": 100.0 * row["done"]["libdw"] / n,
        "unknown_lu_pct": 100.0 * row["unknown_samples"]["libunwind"] / n,
        "unknown_dw_pct": 100.0 * row["unknown_samples"]["libdw"] / n,
        "avg_depth_lu": row["depth"]["libunwind"] / n,
        "avg_depth_dw": row["depth"]["libdw"] / n,
    }


def baseline_summary(rows, scenario):
    entries = {}
    for row in rows:
        name = row["name"]
        if name in entries:
            raise ValueError(f"{name}: duplicate recording name")
        if not row["n"] or row["unpaired"]:
            raise ValueError(f"{name}: baseline requires nonempty, fully paired samples")
        for style in STYLES:
            if not row["depth"][style]:
                raise ValueError(f"{name}: no user frames from {style}")
        entries[name] = row_summary(row)
    return {"version": 1, "scenario": scenario, "entries": entries}


def check_baseline(path, summary, tolerance, depth_tolerance=None):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ValueError(f"{path}: unsupported or empty baseline")
    expected = data.get("entries")
    if not isinstance(expected, dict) or not expected or "scenario" not in data:
        raise ValueError(f"{path}: invalid baseline")
    if data["scenario"] != summary["scenario"]:
        raise ValueError(f"{path}: expected scenario {data['scenario']!r}")
    actual = summary["entries"]
    errors = [f"{name}: missing recording" for name in sorted(expected.keys() - actual.keys())]
    for name, cur in actual.items():
        if name not in expected:
            errors.append(f"{name}: missing from baseline")
            continue
        base = expected[name]
        metrics = BASELINE_MIN_METRICS + BASELINE_MAX_METRICS
        if depth_tolerance is not None:
            metrics += ("avg_depth_lu", "avg_depth_dw")
        for metric in metrics:
            depth = metric.startswith("avg_depth_")
            old = base.get(metric) if isinstance(base, dict) else None
            if type(old) not in (int, float) or not 0 <= old < math.inf or (not depth and old > 100):
                raise ValueError(f"{path}: missing or invalid {name} {metric}")
            new = cur[metric]
            higher_is_better = depth or metric in BASELINE_MIN_METRICS
            change = old - new if higher_is_better else new - old
            limit = depth_tolerance if depth else tolerance
            if change > limit and not math.isclose(change, limit, rel_tol=1e-12):
                direction = "dropped" if higher_is_better else "rose"
                unit = " frames" if depth else "%"
                errors.append(f"{name}: {metric} {direction} from {old:.9g}{unit} to {new:.9g}{unit}")
    return errors


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--perf", default="perf")
    ap.add_argument("--symfs", help="root containing the recorded executables and libraries")
    ap.add_argument("--buildid-dir", help="perf build-id cache directory")
    ap.add_argument(
        "--no-inline", action="store_true", help="disable inline frame expansion"
    )
    checks = ap.add_mutually_exclusive_group()
    checks.add_argument(
        "--scenario",
        choices=(*SCENARIOS, *LANDMARK_SCENARIOS, *BOUNDED_STOP_SCENARIOS),
        help="report scenario chains",
    )
    checks.add_argument(
        "--v8", dest="jit_runtime", action="store_const", const="v8",
        help="compare a raw and injected V8 profile",
    )
    checks.add_argument(
        "--jit-runtime", choices=JIT_CHAINS, help="compare raw and injected JIT profiles for one runtime"
    )
    checks.add_argument(
        "--python", action="store_true", help="compare a raw and injected CPython profile"
    )
    ap.add_argument(
        "--allow-libunwind-prefix", action="store_true",
        help="allow libunwind to stop at the leaf (spin) for the .debug_frame-only c_shlib replay",
    )
    ap.add_argument(
        "--expect-current",
        action="store_true",
        help="check documented current-backend divergences for scenarios in KNOWN_DIVERGENCES "
        "and EMPTY_CHAIN_DIVERGENCES",
    )
    ap.add_argument(
        "--examples", type=int, default=1, help="example chains per pattern"
    )
    ap.add_argument(
        "--patterns", type=int, default=6, help="patterns to show per program"
    )
    baseline = ap.add_mutually_exclusive_group()
    baseline.add_argument("--write-baseline", type=Path, help="write summary baseline JSON to PATH")
    baseline.add_argument("--baseline", type=Path, help="compare run summary against baseline JSON at PATH")
    ap.add_argument(
        "--tolerance",
        type=float,
        default=5.0,
        help="allowed percentage-point drift against --baseline (default: 5.0)",
    )
    ap.add_argument(
        "--depth-tolerance", type=float, metavar="FRAMES",
        help="also check for a drop in mean depth beyond this many frames",
    )
    ap.add_argument(
        "--symbol-map", action="append", default=[], type=Path,
        help="pre-strip JSON symbol map verified against the recorded build ID",
    )
    ap.add_argument("data", nargs="+", help="perf.data files")
    args = ap.parse_args()
    if args.allow_libunwind_prefix and args.scenario != "c_shlib":
        ap.error("--allow-libunwind-prefix requires --scenario c_shlib")
    if not 0 <= args.tolerance <= 100:
        ap.error("--tolerance must be between 0 and 100")
    if args.depth_tolerance is not None:
        if not args.baseline or not 0 <= args.depth_tolerance < math.inf:
            ap.error("--depth-tolerance requires --baseline and a finite nonnegative value")
    if args.no_inline and args.scenario in INLINE_SCENARIOS:
        ap.error(f"--scenario {args.scenario} checks inlined frames and needs inline expansion")
    paired_jit = args.jit_runtime or args.python
    if paired_jit and len(args.data) != 2:
        option = "--jit-runtime" if args.jit_runtime else "--python"
        ap.error(f"{option} requires two files in order: raw recording, injected recording")

    try:
        symbol_maps = [(path, load_symbol_map(path)) for path in args.symbol_map]
    except (OSError, ValueError) as err:
        ap.error(str(err))
    seen_map_dsos = set()
    for path, sym_map in symbol_maps:
        if sym_map["dso"] in seen_map_dsos:
            ap.error(f"duplicate --symbol-map for {sym_map['dso']}: {path}")
        seen_map_dsos.add(sym_map["dso"])

    check_lazy = False
    if args.scenario == "alias_binding":
        help_text = subprocess.run([args.perf, "script", "-h"], stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True).stdout
        check_lazy = "--lazy-load-symbols" in help_text
        if not check_lazy:
            print("alias_binding: perf script lacks --lazy-load-symbols, skipping lazy replay", file=sys.stderr)

    def replay(data, style=None):
        opts = dict(symfs=args.symfs, buildid_dir=args.buildid_dir, no_inline=args.no_inline,
                    keep_ip=args.scenario == "alias_binding", seen_losses=seen_losses)
        samples, elapsed = perf_script(args.perf, data, style, **opts)
        if check_lazy:
            lazy, _ = perf_script(args.perf, data, style, lazy_symbols=True, **opts)
            if lazy != samples:
                raise RuntimeError(f"{style or 'sample IPs'}: lazy symbol loading changed samples")
        return samples, elapsed

    rows = []
    jit_reports = []
    seen_losses = set()
    activated_maps = set()
    checks_ok = True
    for data in args.data:
        losses_before = len(seen_losses)
        name = os.path.basename(data).removesuffix(".data")
        reports = {}
        for style in STYLES:
            try:
                reports[style] = replay(data, style)
            except RuntimeError as err:
                if not (args.scenario or paired_jit):
                    sys.exit(str(err))
                print(f"{name}: {err}", file=sys.stderr)
                checks_ok = False
        if paired_jit:
            jit_reports.append(reports)
        if args.scenario:
            try:
                sampled, _ = replay(data)
            except RuntimeError as err:
                print(f"{name}: {err}", file=sys.stderr)
                checks_ok = False
                sampled = {}
            # An unparsed recorded IP can silently drop a qualifying sample
            # before any of the scenario checks see its chain.
            if count := count_unparsed(sampled):
                print(f"{name} sample IPs: {count} <unparsed> frame(s)")
                checks_ok = False
        if symbol_maps:
            seen_dsos = {
                os.path.basename(frame[1])
                for s_map in (
                    ([sampled] if args.scenario else [])
                    + [samples for samples, _ in reports.values()]
                )
                for chain in s_map.values()
                for frame in chain
            }
            active_maps = [m for _, m in symbol_maps if m["dso"] in seen_dsos]
            verified_maps = []
            for sym_map in active_maps:
                activated_maps.add(sym_map["dso"])
                try:
                    rec_bid = recorded_build_id_for_dso(args.perf, data, sym_map["dso"])
                except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as err:
                    print(f"{name}: {err}", file=sys.stderr)
                    checks_ok = False
                    continue
                if rec_bid != sym_map["build_id"]:
                    print(
                        f"{name}: recorded build ID {rec_bid} for {sym_map['dso']} "
                        f"!= symbol map {sym_map['build_id']}",
                        file=sys.stderr,
                    )
                    checks_ok = False
                    continue
                verified_maps.append(sym_map)
            if verified_maps:
                keep_ip = args.scenario == "alias_binding"
                if args.scenario:
                    apply_symbol_maps(sampled, verified_maps, keep_ip=keep_ip)
                for samples, _ in reports.values():
                    apply_symbol_maps(samples, verified_maps, keep_ip=keep_ip)
        if args.scenario:
            checks_ok &= check_scenario_reports(
                name,
                args.scenario,
                sampled,
                reports,
                expect_current=args.expect_current,
                allow_libunwind_prefix=args.allow_libunwind_prefix,
            )
        if args.scenario and len(seen_losses) > losses_before:
            print(f"{name}: perf reported lost samples or chunks during replay")
            checks_ok = False
        unparsed = {
            style: count_unparsed(samples) for style, (samples, _) in reports.items()
        }
        if args.scenario:
            # A frame line the parser could not split into symbol and DSO
            # must not slip between two landmarks unnoticed.
            for style, count in unparsed.items():
                if count:
                    print(f"{name} {style}: {count} <unparsed> frame(s)")
                    checks_ok = False
        if len(reports) < len(STYLES):
            continue
        (lu_s, lu_t), (dw_s, dw_t) = reports.values()
        keys = sorted(set(lu_s) & set(dw_s))
        kinds = collections.Counter()
        patterns = collections.defaultdict(list)
        unknown = {s: 0 for s in STYLES}
        unknown_samples = {s: 0 for s in STYLES}
        done = {s: 0 for s in STYLES}
        depth = {s: 0 for s in STYLES}
        for k in keys:
            lu, dw = lu_s[k], dw_s[k]
            for s, c in (("libunwind", lu), ("libdw", dw)):
                u = sum(f[0] == "[unknown]" for f in c)
                unknown[s] += u
                unknown_samples[s] += bool(u)
                done[s] += complete(c)
                depth[s] += len(c)
            kind, i = classify(lu, dw)
            kinds[kind] += 1
            if kind == "same":
                continue
            ctx = fmt(lu[i - 1]) if i else "<sample ip>"
            if kind == "diverge":
                same_sym = (
                    lu[i][0] == dw[i][0]
                    and lu[i][2] is None
                    and dw[i][2] is None
                )
                pat = (
                    f"after {ctx}: libunwind {fmt(lu[i], same_sym)}"
                    f" / libdw {fmt(dw[i], same_sym)}"
                )
            elif kind == "libunwind shorter":
                pat = f"after {ctx}: libunwind stops, libdw continues with {fmt(dw[i])}"
            else:
                pat = f"after {ctx}: libdw stops, libunwind continues with {fmt(lu[i])}"
            patterns[pat].append((lu, dw))
        n = len(keys) or 1
        rows.append(
            dict(
                name=name,
                n=len(keys),
                kinds=kinds,
                unknown=unknown,
                unknown_samples=unknown_samples,
                unparsed=unparsed,
                done=done,
                depth=depth,
                patterns=patterns,
                t=(lu_t, dw_t),
                unpaired=len(set(lu_s) ^ set(dw_s)),
            )
        )

    if args.jit_runtime:
        try:
            ips = [
                perf_script(
                    args.perf, data, keep_ip=True, symfs=args.symfs,
                    buildid_dir=args.buildid_dir, no_inline=True, seen_losses=seen_losses,
                )[0]
                for data in args.data
            ]
        except RuntimeError as err:
            print(err, file=sys.stderr)
            checks_ok = False
        else:
            if not report_jit(args.jit_runtime, *ips, *jit_reports):
                checks_ok = False
    if args.python:
        try:
            sampled, _ = perf_script(
                args.perf, args.data[1], symfs=args.symfs, buildid_dir=args.buildid_dir,
                no_inline=args.no_inline, seen_losses=seen_losses,
            )
        except RuntimeError as err:
            print(err, file=sys.stderr)
            checks_ok = False
        else:
            expected = ("py_hot", "py_spin", "py_callback", "py_bridge", "py_outer")
            for name, reports in zip(("Python raw", "Python injected"), jit_reports):
                if not report_landmarks(name, reports, sampled, expected):
                    checks_ok = False
    for path, sym_map in symbol_maps:
        if sym_map["dso"] not in activated_maps:
            print(
                f"symbol map {path} ({sym_map['dso']}): never matched any recording",
                file=sys.stderr,
            )
            checks_ok = False
    if not rows:
        sys.exit(1)

    hdr = (
        f"{'program':26} {'samples':>7} {'same':>6} {'lu<dw':>6} {'dw<lu':>6} {'diverge':>7}"
        f" {'complete lu/dw':>15} {'[unknown] lu/dw':>16} {'unparsed lu/dw':>15} {'avg depth lu/dw':>16}"
        f" {'script s lu/dw':>15}"
    )
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        n, k = r["n"] or 1, r["kinds"]

        def pct(v, n=n):
            return f"{100 * v / n:5.1f}%"

        print(
            f"{r['name']:26} {r['n']:7} {pct(k['same']):>6} {pct(k['libunwind shorter']):>6}"
            f" {pct(k['libdw shorter']):>6} {pct(k['diverge']):>7}"
            f" {pct(r['done']['libunwind']):>7}/{pct(r['done']['libdw']):>6}"
            f" {r['unknown']['libunwind']:>8}/{r['unknown']['libdw']:<7}"
            f" {r['unparsed']['libunwind']:>7}/{r['unparsed']['libdw']:<7}"
            f" {r['depth']['libunwind'] / n:>8.1f}/{r['depth']['libdw'] / n:<7.1f}"
            f" {r['t'][0]:>7.2f}/{r['t'][1]:<7.2f}"
        )
    print(
        "\nlu<dw: libunwind chain is a strict prefix of the libdw one (libunwind stopped early)"
    )
    print(
        "complete: outermost frame is a stack root (_start, clone3, start_thread, runtime.goexit, ...)"
    )

    for r in rows:
        if not r["patterns"] and not r["unpaired"]:
            continue
        print(
            f"\n=== {r['name']}: {r['n'] - r['kinds']['same']} differing samples"
            + (f", {r['unpaired']} unpaired" if r["unpaired"] else "")
        )
        top = sorted(r["patterns"].items(), key=lambda kv: -len(kv[1]))[: args.patterns]
        for pat, ex in top:
            print(f"  {len(ex):5}x {pat}")
            for lu, dw in ex[: args.examples]:
                print(f"         libunwind: {' < '.join(map(fmt, lu)) or '<empty>'}")
                print(f"         libdw:     {' < '.join(map(fmt, dw)) or '<empty>'}")
    if not checks_ok:
        sys.exit(1)
    if args.write_baseline or args.baseline:
        try:
            scenario = "python" if args.python else args.jit_runtime or args.scenario
            summary = baseline_summary(rows, scenario)
            if args.write_baseline:
                args.write_baseline.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
                print(f"\nWrote baseline to {args.write_baseline}.")
            else:
                errors = check_baseline(args.baseline, summary, args.tolerance, args.depth_tolerance)
                if errors:
                    sys.exit("Baseline regressions:\n" + "\n".join(errors))
                print(f"\nBaseline check passed (tolerance {args.tolerance:g} percentage points).")
        except (OSError, ValueError) as err:
            sys.exit(f"Baseline error: {err}")


if __name__ == "__main__":
    main()
