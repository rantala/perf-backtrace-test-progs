# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>

import sys

import _pywork


def py_spin(rounds):
    # Sample a distinct native IP even if neither unwinder reaches this frame.
    return _pywork.hot(rounds)


def py_callback(rounds):
    return py_spin(rounds)


def py_outer(rounds):
    return _pywork.bridge(py_callback, rounds)


if __name__ == "__main__":
    if not sys.is_stack_trampoline_active():
        sys.exit("CPython perf_jit stack trampolines are inactive")
    rounds = int(sys.argv[1])
    if rounds <= 0:
        sys.exit("ROUNDS must be positive")
    print(py_outer(rounds))
