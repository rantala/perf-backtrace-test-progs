#include "ns-hop.h"

__attribute__((noinline)) unsigned long ns_hop(const struct hop *steps)
{
    hop_fn next = steps->next;
    return next(steps + 1) + 1;
}
