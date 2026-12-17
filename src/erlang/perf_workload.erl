%% SPDX-License-Identifier: MIT
%% Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
%% outer/2 > inner/1 > spin/2. Both loops use tail recursion.
-module(perf_workload).
-export([main/0]).

spin(200000, V) -> V;
spin(I, V) -> spin(I + 1, ((V bxor I) * 16777619) band 16#ffffffff).

inner(V) -> spin(0, V) bxor 13.

outer(0, V) -> V;
outer(N, V) -> outer(N - 1, (inner(V) + N) band 16#ffffffff).

main() ->
    [Rounds] = init:get_plain_arguments(),
    io:format("~B~n", [outer(list_to_integer(Rounds), 0)]).
