// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
import Glibc

// swiftOuter awaits swiftInner, which resumes after Task.yield() and calls swiftSpin.
@inline(never)
func swiftSpin(_ seed: UInt32) -> UInt32 {
    var v = seed
    for i in UInt32(0)..<200000 {
        v = (v ^ i) &* 16777619
    }
    return v
}

@inline(never)
func swiftInner(_ seed: UInt32) async -> UInt32 {
    await Task.yield()
    return swiftSpin(seed) ^ 13
}

@inline(never)
func swiftOuter(_ rounds: UInt32) async -> UInt32 {
    var v: UInt32 = 0
    for n in (1...rounds).reversed() {
        v = await swiftInner(v) &+ n
    }
    return v
}

@main
struct Workload {
    static func main() async {
        guard CommandLine.arguments.count == 2,
              let rounds = UInt32(CommandLine.arguments[1]), rounds > 0 else {
            print("Usage: swift-async ROUNDS")
            exit(2)
        }
        print(await swiftOuter(rounds))
    }
}
