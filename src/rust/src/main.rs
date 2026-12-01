// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
//! Rust workload. Every scenario ends in spin():
//!
//!   recursion:  main > scenario_recursion > recurse x16 > spin
//!   generic:    main > scenario_generic > generic_work::<Wrapper> > Work::work > spin
//!   closure:    main > scenario_closure > apply::<closure> > closure > spin
//!   dyn:        main > scenario_dyn > <Impl as Work>::work (vtable call) > spin
//!   sort:       main > scenario_sort > slice::sort_by internals > comparator > spin
//!   iterator:   main > scenario_iter > Iterator::sum/map adapters > closure > spin
//!   panic:      main > scenario_panic > catch_unwind > panicker; spin in Drop during unwind
//!   thread:     std thread trampoline > closure > recurse x8 > spin
//!   ffi:        main > scenario_ffi > ffi_trampoline (extern "C") > ffi_cb > spin
//!   async:      main > scenario_async > Future::poll > async_work::{{closure}} > spin
use std::future::Future;
use std::hint::black_box;
use std::panic;
use std::pin::pin;
use std::task::{Context, Poll, RawWaker, RawWakerVTable, Waker};

#[inline(never)]
fn spin(n: u64) -> u64 {
    let mut s: u64 = 0;
    for i in 0..n {
        s = s.wrapping_add(i ^ (s >> 3));
    }
    black_box(s)
}

#[inline(never)]
fn recurse(depth: u32, n: u64) -> u64 {
    if depth == 0 {
        return spin(n);
    }
    black_box(recurse(depth - 1, n)) + depth as u64
}

trait Work {
    fn work(&self, n: u64) -> u64;
}

struct Impl;
impl Work for Impl {
    #[inline(never)]
    fn work(&self, n: u64) -> u64 {
        spin(n) + 1
    }
}

struct Wrapper<T>(T);
impl<T: Work> Work for Wrapper<T> {
    #[inline(never)]
    fn work(&self, n: u64) -> u64 {
        self.0.work(n) + 2
    }
}

#[inline(never)]
fn generic_work<W: Work>(w: &W, n: u64) -> u64 {
    w.work(n)
}

#[inline(never)]
fn apply<F: Fn(u64) -> u64>(f: F, n: u64) -> u64 {
    f(n) + 1
}

#[inline(never)]
fn scenario_recursion(n: u64) -> u64 {
    recurse(16, n)
}

#[inline(never)]
fn scenario_generic(n: u64) -> u64 {
    generic_work(&Wrapper(Impl), n)
}

#[inline(never)]
fn scenario_closure(n: u64) -> u64 {
    let k = black_box(3u64);
    apply(move |x| spin(x) + k, n)
}

#[inline(never)]
fn scenario_dyn(n: u64) -> u64 {
    let w: Box<dyn Work> = black_box(Box::new(Impl));
    w.work(n)
}

#[inline(never)]
fn scenario_sort(n: u64) -> u64 {
    let mut v: Vec<u64> = (0..24).map(|i| (i * 7919) % 24).collect();
    v.sort_by(|a, b| {
        spin(n / 128);
        a.cmp(b)
    });
    v[0]
}

#[inline(never)]
fn scenario_iter(n: u64) -> u64 {
    (0..4u64).map(|i| spin(n / 4) ^ i).sum()
}

struct Guard(u64);
impl Drop for Guard {
    #[inline(never)]
    fn drop(&mut self) {
        black_box(spin(self.0));
    }
}

#[inline(never)]
fn panicker(depth: u32, n: u64) {
    let _g = Guard(n / 4);
    if depth == 0 {
        panic!("boom");
    }
    panicker(depth - 1, n);
}

#[inline(never)]
fn scenario_panic(n: u64) -> u64 {
    let r = panic::catch_unwind(|| panicker(4, n));
    r.is_err() as u64
}

#[inline(never)]
fn scenario_thread(n: u64) -> u64 {
    std::thread::spawn(move || recurse(8, n)).join().unwrap()
}

#[inline(never)]
extern "C" fn ffi_cb(n: u64) -> u64 {
    spin(n) + 1
}

#[inline(never)]
extern "C" fn ffi_trampoline(cb: extern "C" fn(u64) -> u64, n: u64) -> u64 {
    cb(n) + 2
}

#[inline(never)]
fn scenario_ffi(n: u64) -> u64 {
    let cb: extern "C" fn(u64) -> u64 = black_box(ffi_cb);
    ffi_trampoline(cb, n)
}

struct YieldOnce(bool);
impl Future for YieldOnce {
    type Output = ();
    fn poll(mut self: std::pin::Pin<&mut Self>, _cx: &mut Context<'_>) -> Poll<()> {
        if self.0 {
            Poll::Ready(())
        } else {
            self.0 = true;
            Poll::Pending
        }
    }
}

async fn async_work(n: u64) -> u64 {
    let a = spin(n / 2);
    YieldOnce(false).await;
    a.wrapping_add(spin(n / 2))
}

#[inline(never)]
fn scenario_async(n: u64) -> u64 {
    fn noop_clone(p: *const ()) -> RawWaker {
        RawWaker::new(p, &VTABLE)
    }
    fn noop(_: *const ()) {}
    static VTABLE: RawWakerVTable = RawWakerVTable::new(noop_clone, noop, noop, noop);

    let waker = unsafe { Waker::from_raw(RawWaker::new(std::ptr::null(), &VTABLE)) };
    let mut cx = Context::from_waker(&waker);
    let mut fut = pin!(async_work(n));
    loop {
        if let Poll::Ready(v) = fut.as_mut().poll(&mut cx) {
            return v;
        }
    }
}

fn main() {
    panic::set_hook(Box::new(|_| {})); // keep panics quiet
    let rounds: u32 = std::env::args().nth(1).and_then(|s| s.parse().ok()).unwrap_or(40);
    let n = black_box(2_000_000u64);
    let mut acc = 0u64;
    for _ in 0..rounds {
        acc = acc.wrapping_add(scenario_recursion(n));
        acc = acc.wrapping_add(scenario_generic(n));
        acc = acc.wrapping_add(scenario_closure(n));
        acc = acc.wrapping_add(scenario_dyn(n));
        acc = acc.wrapping_add(scenario_sort(n));
        acc = acc.wrapping_add(scenario_iter(n));
        acc = acc.wrapping_add(scenario_panic(n));
        acc = acc.wrapping_add(scenario_thread(n));
        acc = acc.wrapping_add(scenario_ffi(n));
        acc = acc.wrapping_add(scenario_async(n));
    }
    black_box(acc);
}
