-- SPDX-License-Identifier: MIT
-- Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
-- ghcOuter > ghcInner > ghcSpin on the Haskell stack.
{-# LANGUAGE BangPatterns #-}

module Main (main, ghcSpin, ghcInner, ghcOuter) where

import Data.Bits (xor)
import Data.Word (Word32)
import System.Environment (getArgs)
import System.Exit (die)
import Text.Read (readMaybe)

{-# NOINLINE ghcSpin #-}
ghcSpin :: Word32 -> Word32 -> Word32
ghcSpin 200000 !v = v
ghcSpin i !v = ghcSpin (i + 1) ((v `xor` i) * 16777619)

{-# NOINLINE ghcInner #-}
ghcInner :: Word32 -> Word32
ghcInner v = ghcSpin 0 v `xor` 13

{-# NOINLINE ghcOuter #-}
ghcOuter :: Int -> Word32 -> Word32
ghcOuter 0 !v = v
ghcOuter n !v = ghcOuter (n - 1) (ghcInner v + fromIntegral n)

main :: IO ()
main = do
    args <- getArgs
    case args of
        [arg] | Just n <- readMaybe arg, n > 0 -> print (ghcOuter n 0)
        _ -> die "Usage: haskell ROUNDS"
