#define _GNU_SOURCE
#include <dlfcn.h>
#include <inttypes.h>
#include <link.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "ns-hop.h"

extern char __start_nsspin[], __stop_nsspin[];

__attribute__((noinline, section("nsspin")))
unsigned long namespace_leaf(const struct hop *unused)
{
    unsigned long value = 1;
    (void)unused;
    for (unsigned long i = 0; i < 180000000UL; i++)
        value = (value * 3 + 1) ^ i;
    return value;
}

static uint64_t nanoseconds(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
        perror("clock_gettime");
        exit(1);
    }
    return (uint64_t)now.tv_sec * 1000000000 + now.tv_nsec;
}

__attribute__((noinline))
static void measure(const char *label, hop_fn hops[2])
{
    struct hop plan[4] = {
        { hops[label[1] - 'a'] },
        { hops[label[2] - 'a'] },
        { hops[label[3] - 'a'] },
        { namespace_leaf },
    };
    uint64_t begin = nanoseconds();
    unsigned long result = hops[label[0] - 'a'](plan);
    uint64_t end = nanoseconds();
    printf("%s %d %d %" PRIu64 " %" PRIu64 " %p %p %lx\n", label,
           getpid(), gettid(), begin, end,
           (void *)__start_nsspin, (void *)__stop_nsspin, result);
}

int main(int argc, char **argv)
{
    void *handles[2];
    hop_fn hops[2];
    if (argc != 2 && argc != 3)
        return 2;
    handles[0] = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (argc == 3 && strcmp(argv[2], "--single") == 0)
        handles[1] = handles[0];
    else
        handles[1] = dlmopen(LM_ID_NEWLM, argc == 3 ? argv[2] : argv[1],
                             RTLD_NOW | RTLD_LOCAL);
    for (size_t i = 0; i < 2; i++) {
        Dl_info info;
        const ElfW(Sym) *sym;
        Lmid_t lmid;
        if (!handles[i] || !(hops[i] = dlsym(handles[i], "ns_hop")) ||
            !dladdr1((void *)hops[i], &info, (void **)&sym, RTLD_DL_SYMENT) ||
            dlinfo(handles[i], RTLD_DI_LMID, &lmid) != 0) {
            fprintf(stderr, "cannot inspect namespace %zu: %s\n", i, dlerror());
            return 1;
        }
        printf("map %c %ld %p %p %p %s\n", (int)('a' + i), (long)lmid,
               info.dli_fbase, (void *)hops[i], (char *)hops[i] + sym->st_size,
               info.dli_fname);
    }
    measure("aaaa", hops);
    measure("abab", hops);
    measure("baba", hops);
    measure("bbbb", hops);
    return 0;
}
