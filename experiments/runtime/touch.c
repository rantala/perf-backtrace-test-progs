#include <stddef.h>

void touch(unsigned char *buf, size_t size)
{
    buf[0] = 3;
    buf[size - 1] = 7;
}
