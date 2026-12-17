# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# juliaOuter > juliaInner > juliaSpin.
@noinline function juliaSpin(v::UInt32)
    for i in UInt32(0):UInt32(199999)
        v = xor(v, i) * UInt32(16777619)
    end
    return v
end

@noinline juliaInner(v) = xor(juliaSpin(v), UInt32(13))

@noinline function juliaOuter(rounds)
    v = UInt32(0)
    for n in rounds:-1:1
        v = juliaInner(v) + UInt32(n)
    end
    return v
end

println(juliaOuter(parse(Int, only(ARGS))))
