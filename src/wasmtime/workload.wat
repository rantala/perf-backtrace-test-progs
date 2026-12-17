;; SPDX-License-Identifier: MIT
;; Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
;; wasmOuter > wasmInner > wasmSpin. Disable inlining when recording.
(module
  (func $wasmSpin (param $v i32) (result i32) (local $i i32)
    (loop $more
      (local.set $v
        (i32.mul (i32.xor (local.get $v) (local.get $i)) (i32.const 16777619)))
      (local.set $i (i32.add (local.get $i) (i32.const 1)))
      (br_if $more (i32.lt_u (local.get $i) (i32.const 200000))))
    (local.get $v))

  (func $wasmInner (param $v i32) (result i32)
    (i32.xor (call $wasmSpin (local.get $v)) (i32.const 13)))

  (func $wasmOuter (export "run") (param $rounds i32) (result i64) (local $v i32)
    (loop $more
      (local.set $v (i32.add (call $wasmInner (local.get $v)) (local.get $rounds)))
      (local.set $rounds (i32.sub (local.get $rounds) (i32.const 1)))
      (br_if $more (i32.gt_s (local.get $rounds) (i32.const 0))))
    (i64.extend_i32_u (local.get $v))))
