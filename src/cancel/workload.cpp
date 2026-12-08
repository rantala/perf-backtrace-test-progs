// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
/*
 * Compare glibc's forced unwind of a thread blocked in read() with a C++
 * exception. In both cases the landing pad calls the same RAII destructor.
 */
#include <cerrno>
#include <climits>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <mutex>
#include <pthread.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#define NOINLINE __attribute__((noinline))

static volatile unsigned long sink;

NOINLINE unsigned long cancel_spin(unsigned long n)
{
	unsigned long sum = 0;

	for (unsigned long i = 0; i < n; i++)
		sum += i ^ (sum >> 3);
	return sum;
}

struct CancelGuard {
	NOINLINE ~CancelGuard();
};

CancelGuard::~CancelGuard()
{
	sink = cancel_spin(2000000);
}

struct CancelWork {
	explicit CancelWork(int fd) : read_fd(fd) {}

	int read_fd;
	std::mutex mutex;
	std::condition_variable tid_ready;
	pid_t tid = 0;
};

NOINLINE void cancel_block_in_read(int fd)
{
	char byte;

	if (read(fd, &byte, sizeof(byte)) < 0)
		std::perror("read");
}

NOINLINE void *cancel_worker(void *arg)
{
	auto *work = static_cast<CancelWork *>(arg);
	CancelGuard guard;

	/* New pthreads have cancellation enabled and deferred. */
	{
		std::lock_guard<std::mutex> lock(work->mutex);
		work->tid = gettid();
	}
	work->tid_ready.notify_one();
	cancel_block_in_read(work->read_fd);
	return nullptr;
}

struct ControlException {};

[[noreturn]] NOINLINE void throw_with_guard()
{
	CancelGuard guard;
	throw ControlException{};
}

NOINLINE void *throw_worker(void *)
{
	try {
		throw_with_guard();
	} catch (const ControlException &) {
		return nullptr;
	}
}

static bool wait_for_read(pid_t tid, int read_fd)
{
	const struct timespec delay = {0, 1000000};
	char path[64];

	std::snprintf(path, sizeof(path), "/proc/self/task/%d/syscall", tid);
	int fd = open(path, O_RDONLY | O_CLOEXEC);

	if (fd < 0) {
		std::perror(path);
		return false;
	}

	/* Confirm the worker entered the pipe read before sending cancellation. */
	for (int attempt = 0; attempt < 1000; attempt++) {
		unsigned long syscall_fd;
		long syscall_nr;
		char line[256];
		ssize_t len = pread(fd, line, sizeof(line) - 1, 0);

		if (len > 0) {
			line[len] = '\0';
			if (std::sscanf(line, "%ld %lx", &syscall_nr, &syscall_fd) == 2 &&
			    syscall_nr == SYS_read &&
			    syscall_fd == static_cast<unsigned long>(read_fd)) {
				close(fd);
				return true;
			}
		} else if (len < 0 && errno != EINTR && errno != EAGAIN) {
			std::perror(path);
			close(fd);
			return false;
		}
		nanosleep(&delay, nullptr);
	}
	close(fd);
	std::fprintf(stderr, "worker did not block in read\n");
	return false;
}

static bool pthread_ok(int error, const char *operation)
{
	if (error == 0)
		return true;
	std::fprintf(stderr, "%s: %s\n", operation, std::strerror(error));
	return false;
}

static bool run_cancel()
{
	int fds[2];
	pthread_t thread;

	if (pipe(fds) != 0) {
		std::perror("pipe");
		return false;
	}
	CancelWork work{fds[0]};
	if (!pthread_ok(pthread_create(&thread, nullptr, cancel_worker, &work),
			"pthread_create")) {
		close(fds[1]);
		close(fds[0]);
		return false;
	}

	pid_t tid;
	{
		std::unique_lock<std::mutex> lock(work.mutex);
		work.tid_ready.wait(lock, [&work] { return work.tid != 0; });
		tid = work.tid;
	}
	bool canceled = wait_for_read(tid, fds[0]) &&
			pthread_ok(pthread_cancel(thread), "pthread_cancel");
	if (!canceled)
		close(fds[1]);	/* Unblock the worker so it can be joined. */

	void *result;
	bool joined = pthread_ok(pthread_join(thread, &result), "pthread_join");

	if (canceled)
		close(fds[1]);
	close(fds[0]);
	if (!canceled || !joined)
		return false;
	if (result != PTHREAD_CANCELED) {
		std::fprintf(stderr, "worker did not exit via cancellation\n");
		return false;
	}
	return true;
}

static bool run_throw()
{
	pthread_t thread;

	return pthread_ok(pthread_create(&thread, nullptr, throw_worker, nullptr),
			  "pthread_create") &&
	       pthread_ok(pthread_join(thread, nullptr), "pthread_join");
}

int main(int argc, char **argv)
{
	const char *scenario = argc > 2 ? argv[2] : "cancel";
	bool cancel = std::strcmp(scenario, "cancel") == 0;
	long rounds = 40;
	char *end = nullptr;

	if (argc > 1)
		rounds = std::strtol(argv[1], &end, 10);
	if (argc > 3 || (end && *end) || rounds < 1 || rounds > INT_MAX ||
	    (!cancel && std::strcmp(scenario, "throw") != 0)) {
		std::fprintf(stderr, "usage: %s [rounds [cancel|throw]]\n", argv[0]);
		return 2;
	}

	for (long i = 0; i < rounds; i++) {
		if (!(cancel ? run_cancel() : run_throw()))
			return 1;
	}
	return 0;
}
