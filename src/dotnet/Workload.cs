// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
// DotnetOuter > DotnetInner > DotnetSpin.
using System;
using System.Runtime.CompilerServices;

class Workload
{
    [MethodImpl(MethodImplOptions.NoInlining)]
    static uint DotnetSpin(uint v)
    {
        for (uint i = 0; i < 200000; i++)
            v = (v ^ i) * 16777619;
        return v;
    }

    [MethodImpl(MethodImplOptions.NoInlining)]
    static uint DotnetInner(uint v) => DotnetSpin(v) ^ 13;

    [MethodImpl(MethodImplOptions.NoInlining)]
    static uint DotnetOuter(int rounds)
    {
        uint v = 0;
        for (int i = 0; i < rounds; i++)
            v = DotnetInner(v) + (uint)(rounds - i);
        return v;
    }

    static void Main(string[] args) => Console.WriteLine(DotnetOuter(int.Parse(args[0])));
}
