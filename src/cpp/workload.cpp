// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * C++ workload. Every scenario ends in spin():
 *
 *   template:   main > scenario_template > Rec<12>::run > ... > Rec<0>::run > spin
 *   function:   main > scenario_function > std::function<> invoker > lambda > spin
 *   virtual:    main > scenario_virtual > Derived::work or OtherDerived::work > spin
 *   thunk:      main > scenario_thunk > non-virtual / virtual thunk > Multi::work / VDerived::vwork > spin
 *   sort:       main > scenario_sort > std::sort internals > comparator lambda > spin
 *   exception:  main > scenario_exception > thrower > __cxa_throw > _Unwind_RaiseException
 *               > ... personality/landing pad search; spin in a destructor during unwinding
 *   thread:     std::thread trampoline > thread_fn > Rec<6>::run > ... > spin
 *   coroutine:  main > scenario_coroutine > coroutine_handle::resume > coro_body (gcc: [clone .actor]) > spin
 */
#include <algorithm>
#ifdef HAVE_CPP_COROUTINES
#include <coroutine>
#endif
#include <functional>
#include <memory>
#include <stdexcept>
#include <thread>
#include <vector>
#include <cstdio>
#include <cstdlib>
#include <cstring>

#define NOINLINE __attribute__((noinline))

static volatile unsigned long sink;
static unsigned long iters = 2000000;

NOINLINE unsigned long spin(unsigned long n)
{
	unsigned long s = 0;

	for (unsigned long i = 0; i < n; i++)
		s += i ^ (s >> 3);
	sink = s;
	return s;
}

template <int N> struct Rec {
	static NOINLINE unsigned long run(unsigned long n) { return Rec<N - 1>::run(n) + N; }
};
template <> struct Rec<0> {
	static NOINLINE unsigned long run(unsigned long n) { return spin(n); }
};

NOINLINE void scenario_template() { sink = Rec<12>::run(iters); }

NOINLINE void scenario_function()
{
	std::function<unsigned long(unsigned long)> f = [](unsigned long n) NOINLINE { return spin(n); };
	sink = f(iters);
}

struct Base {
	virtual ~Base() = default;
	virtual unsigned long work(unsigned long n) = 0;
};
struct Derived : Base {
	NOINLINE unsigned long work(unsigned long n) override { return spin(n) + 1; }
};

struct OtherDerived : Base {
	NOINLINE unsigned long work(unsigned long n) override { return spin(n) + 2; }
};

NOINLINE void scenario_virtual(int round)
{
	static Derived first;
	static OtherDerived second;
	Base *b = round & 1 ? static_cast<Base *>(&second) : &first;
	sink = b->work(iters);
}

struct Left {
	unsigned long pad = 1;
	virtual ~Left() = default;
	virtual unsigned long left_work(unsigned long n) = 0;
};
struct Right {
	unsigned long pad2 = 2;
	virtual ~Right() = default;
	virtual unsigned long right_work(unsigned long n) = 0;
};
struct Multi : Left, Right {
	NOINLINE unsigned long left_work(unsigned long n) override { return spin(n) + pad; }
	NOINLINE unsigned long right_work(unsigned long n) override { return spin(n) + pad2; }
};

struct VBase {
	unsigned long vpad = 3;
	virtual ~VBase() = default;
	virtual unsigned long vwork(unsigned long n) = 0;
};
struct VDerived : virtual VBase {
	unsigned long dpad = 4;
	NOINLINE unsigned long vwork(unsigned long n) override { return spin(n) + vpad + dpad; }
};

static NOINLINE unsigned long call_right(Right *r, unsigned long n)
{
	return r->right_work(n) + 1;
}

static NOINLINE unsigned long call_vbase(VBase *v, unsigned long n)
{
	return v->vwork(n) + 1;
}

NOINLINE void scenario_thunk()
{
	std::unique_ptr<Multi> m(new Multi);
	std::unique_ptr<VDerived> vd(new VDerived);

	sink = call_right(m.get(), iters / 2);
	sink = call_vbase(vd.get(), iters / 2);
}

NOINLINE void scenario_sort()
{
	std::vector<int> v(24);

	for (int i = 0; i < 24; i++)
		v[i] = (i * 7919) % 24;
	std::sort(v.begin(), v.end(), [](int a, int b) NOINLINE {
		spin(iters / 128);
		return a < b;
	});
}

struct Guard {
	NOINLINE ~Guard() { spin(iters / 4); }	/* runs during unwinding */
};

NOINLINE void thrower(int depth)
{
	Guard g;

	if (depth == 0)
		throw std::runtime_error("boom");
	thrower(depth - 1);
}

NOINLINE void scenario_exception()
{
	try {
		thrower(4);
	} catch (const std::exception &) {
		sink = sink + 1;
	}
}

static NOINLINE void thread_fn() { sink = Rec<6>::run(iters); }

NOINLINE void scenario_thread()
{
	std::thread t(thread_fn);
	t.join();
}

#ifdef HAVE_CPP_COROUTINES
struct Task {
	struct promise_type {
		Task get_return_object() { return Task{std::coroutine_handle<promise_type>::from_promise(*this)}; }
		std::suspend_always initial_suspend() noexcept { return {}; }
		std::suspend_always final_suspend() noexcept { return {}; }
		void return_void() {}
		void unhandled_exception() { std::terminate(); }
	};
	std::coroutine_handle<promise_type> h;
	~Task() { if (h) h.destroy(); }
};

static NOINLINE Task coro_body(unsigned long n)
{
	sink = spin(n);
	co_await std::suspend_always{};
	sink = spin(n);
}

NOINLINE void scenario_coroutine()
{
	Task t = coro_body(iters / 2);

	t.h.resume();		/* runs until co_await */
	t.h.resume();		/* runs to final_suspend */
}

static NOINLINE Task migrating_coro(unsigned long n)
{
	co_await std::suspend_always{};
	sink = spin(n);
}

extern "C" NOINLINE void coro_resume(Task &task)
{
	task.h.resume();
	sink = sink + 1;
}

extern "C" NOINLINE void coro_thread(Task &task)
{
	coro_resume(task);
	sink = sink + 1;
}

static void scenario_coroutine_migrate()
{
	Task task = migrating_coro(iters);

	task.h.resume();	/* suspend on the main thread */
	std::thread worker(coro_thread, std::ref(task));
	worker.join();
}
#endif

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 40;

	if (argc == 3 && std::strcmp(argv[2], "coroutine_migrate") == 0) {
#ifdef HAVE_CPP_COROUTINES
		for (int r = 0; r < rounds; r++)
			scenario_coroutine_migrate();
		return 0;
#else
		std::fprintf(stderr, "coroutine_migrate requires C++20 coroutines\n");
		return 2;
#endif
	}

	for (int r = 0; r < rounds; r++) {
		scenario_template();
		scenario_function();
		scenario_virtual(r);
		scenario_thunk();
		scenario_sort();
		scenario_exception();
		scenario_thread();
#ifdef HAVE_CPP_COROUTINES
		scenario_coroutine();
#endif
	}
	return 0;
}
