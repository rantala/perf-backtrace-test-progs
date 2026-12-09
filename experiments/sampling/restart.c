#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/time.h>
#include <ucontext.h>
#include <unistd.h>

extern const char sr_at_syscall[], sr_after_syscall[];
extern long sr_read(int fd, void *data, size_t size);
static volatile sig_atomic_t sig_at, sig_after, sig_other, write_errors, write_fd;

__attribute__((noinline, noclone))
void sr_handler(int signo, siginfo_t *info, void *context)
{
    ucontext_t *uc = context;
    uintptr_t pc = uc->uc_mcontext.gregs[REG_RIP];
    const char token = 's';
    (void)info;
    (void)signo;
    if (pc == (uintptr_t) sr_at_syscall)
        sig_at++;
    else if (pc == (uintptr_t) sr_after_syscall)
        sig_after++;
    else
        sig_other++;
    if (write(write_fd, &token, 1) != 1)
        write_errors++;
}

__attribute__((noinline, noclone))
long sr_caller(int fd)
{
    char byte = 0;
    long ret = sr_read(fd, &byte, 1);
    if (ret == 1 && byte != 's')
        return -999;
    return ret;
}

int main(int argc, char **argv)
{
    struct sigaction action = { .sa_sigaction = sr_handler, .sa_flags = SA_SIGINFO };
    struct itimerval timer = { .it_value = { .tv_usec = 5000 } };
    char byte;
    int ends[2], restarted, complete = 0, interrupted = 0;
    if (argc != 2 || (strcmp(argv[1], "on") && strcmp(argv[1], "off")))
        return 2;
    restarted = !strcmp(argv[1], "on");
    if (restarted)
        action.sa_flags |= SA_RESTART;
    if (pipe(ends) || sigemptyset(&action.sa_mask) || sigaction(SIGALRM, &action, NULL))
        return 2;
    write_fd = ends[1];
    for (int i = 0; i < 32; i++) {
        if (setitimer(ITIMER_REAL, &timer, NULL))
            return 2;
        long ret = sr_caller(ends[0]);
        if (ret == 1) {
            complete++;
        } else if (ret == -EINTR && read(ends[0], &byte, 1) == 1 && byte == 's') {
            interrupted++;
        } else {
            return 2;
        }
    }
    printf("signals_at=%d signals_after=%d signals_other=%d complete=%d interrupted=%d write_errors=%d\n",
           (int)sig_at, (int)sig_after, (int)sig_other, complete, interrupted, (int)write_errors);
    return write_errors || sig_other || (restarted ? (sig_at != 32 || complete != 32)
                                                   : (sig_after != 32 || interrupted != 32));
}
