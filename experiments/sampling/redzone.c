#include <signal.h>
#include <stdio.h>
extern void rz_frame(void);
static volatile sig_atomic_t handled;

__attribute__((noinline, noclone))
void rz_handler(int signo)
{
    (void)signo;
    handled++;
}

__attribute__((noinline, noclone))
void rz_caller(void)
{
    rz_frame();
    __asm__ volatile ("" ::: "memory");
}

int main(void)
{
    struct sigaction action = { .sa_handler = rz_handler };
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTRAP, &action, NULL) < 0) {
        perror("sigaction");
        return 1;
    }
    for (int i = 0; i < 64; ++i)
        rz_caller();
    printf("signals=%d\n", (int)handled);
    return handled != 64;
}
