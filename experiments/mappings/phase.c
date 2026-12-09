#define _GNU_SOURCE
#include <inttypes.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

#define NOINLINE __attribute__((noinline, noclone))
#define ROUNDS 400000000UL
typedef unsigned long (*work)(unsigned long);

static uint64_t nanoseconds(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
        perror("clock_gettime");
        exit(1);
    }
    return (uint64_t)now.tv_sec * 1000000000 + now.tv_nsec;
}

#if PHASE == 1
extern unsigned long phase_a_leaf(unsigned long);
extern char phase_a_end[];
#define LEAF phase_a_leaf
#define END phase_a_end
#else
extern unsigned long phase_b_leaf(unsigned long);
extern char phase_b_end[];
#define LEAF phase_b_leaf
#define END phase_b_end
#endif

static void measure(const char *label, work function)
{
    uint64_t begin = nanoseconds();
    unsigned long result = function(ROUNDS);
    uint64_t end = nanoseconds();
    printf("%s %d %d %" PRIu64 " %" PRIu64 " %p %p %lx\n", label,
           getpid(), gettid(), begin, end, (void *)LEAF, (void *)END, result);
    fflush(stdout);
}

#if PHASE == 1
NOINLINE unsigned long before_main_caller(unsigned long n)
{
    return phase_a_leaf(n) + 1;
}

NOINLINE unsigned long before_worker_caller(unsigned long n)
{
    return phase_a_leaf(n) + 2;
}

static void replace_image(const char *next)
{
    execl(next, next, (char *)NULL);
    perror("execl");
    _exit(1);
}

static void *worker(void *next)
{
    measure("before-worker", before_worker_caller);
    replace_image(next);
    return NULL;
}

int main(int argc, char **argv)
{
    pthread_t thread;
    if (argc != 2 && argc != 3)
        return 2;
    measure("before-main", before_main_caller);
    if (argc == 3)
        replace_image(argv[1]);
    if (pthread_create(&thread, NULL, worker, argv[1]) != 0)
        return 1;
    return pthread_join(thread, NULL) == 0 ? 1 : 2;
}
#else
NOINLINE unsigned long after_main_caller(unsigned long n)
{
    return phase_b_leaf(n) + 3;
}

int main(void)
{
    measure("after-main", after_main_caller);
    return 0;
}
#endif
