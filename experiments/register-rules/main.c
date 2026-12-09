#include <stdlib.h>

extern unsigned long outer_frame(unsigned long);
static volatile unsigned long sink;

int main(int argc, char **argv)
{
	int rounds = argc > 1 ? atoi(argv[1]) : 100;
	if (rounds > 0)
		sink = outer_frame(2000000UL * rounds);
	return 0;
}
