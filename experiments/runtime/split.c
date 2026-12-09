#include <stdint.h>
#include <stdio.h>

#define NOINLINE __attribute__((noinline))
void touch(unsigned char *buf, size_t size);
enum { FRAME = 96 * 1024 };

NOINLINE uint64_t split_spin(uint64_t rounds)
{
    uint64_t x = 0;
    for (uint64_t i = 0; i < rounds; ++i)
        x = x * 1664525 + i + 1013904223;
    return x;
}

NOINLINE uint64_t split_large(uint64_t rounds)
{
    unsigned char buf[FRAME];
    touch(buf, sizeof buf);
    uint64_t result = split_spin(rounds);
    touch(buf, sizeof buf);
    return result + buf[0] + buf[sizeof buf - 1];
}

NOINLINE uint64_t split_outer(uint64_t rounds)
{
    return split_large(rounds) + 3;
}

int main(void)
{
    printf("%llu\n", (unsigned long long)split_outer(600000000));
    return 0;
}
