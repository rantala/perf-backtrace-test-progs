// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
// Optimized JavaScript frames: v8Outer > v8Inner > v8Spin.
"use strict";

function v8Spin(iterations, seed) {
    let value = seed;
    for (let i = 0; i < iterations; ++i)
        value = (value + (i ^ (value >>> 3))) | 0;
    return value;
}

function v8Inner(iterations, seed) {
    return (v8Spin(iterations, seed) ^ 13) | 0;
}

function v8Outer(iterations, seed) {
    return (v8Inner(iterations, seed) + 1) | 0;
}

const rounds = Number(process.argv[2] ?? 200);
if (!Number.isSafeInteger(rounds) || rounds < 1) {
    console.error("rounds must be a positive integer");
    process.exit(2);
}

// Generate all three optimized frames before the long loop. The runner
// disables inlining so that each call has its own frame.
%PrepareFunctionForOptimization(v8Spin);
%PrepareFunctionForOptimization(v8Inner);
%PrepareFunctionForOptimization(v8Outer);
let checksum = v8Outer(10, 0);
%OptimizeFunctionOnNextCall(v8Spin);
%OptimizeFunctionOnNextCall(v8Inner);
%OptimizeFunctionOnNextCall(v8Outer);
checksum = v8Outer(10, checksum);

for (let i = 0; i < rounds; ++i)
    checksum = (v8Outer(2000000, checksum) + i) | 0;
console.log(`V8 checksum: ${checksum}`);
