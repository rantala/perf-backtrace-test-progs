    .text
    .globl sr_read
    .type sr_read,@function
sr_read:
    .cfi_startproc
    xorl %eax,%eax
    .size sr_read,.-sr_read
    .globl sr_at_syscall
    .type sr_at_syscall,@function
sr_at_syscall:
    syscall
    .size sr_at_syscall,.-sr_at_syscall
    .globl sr_after_syscall
    .type sr_after_syscall,@function
sr_after_syscall:
    ret
    .size sr_after_syscall,.-sr_after_syscall
    .cfi_endproc
    .section .note.GNU-stack,"",@progbits
