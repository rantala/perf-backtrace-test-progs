#if PHASE == 1
#define LEAF phase_a_leaf
#define END phase_a_end
#define SPILL 24
#else
#define LEAF phase_b_leaf
#define END phase_b_end
#define SPILL 104
#endif
    .section .phase_leaf,"ax",@progbits
    .globl LEAF, END
    .type LEAF,@function
LEAF:
    .cfi_startproc
    subq $SPILL, %rsp
    .cfi_adjust_cfa_offset SPILL
    movq %rsp, (%rsp)
    mov $1, %eax
1:
    lea 1(%rax,%rax,2), %rax
    xor %rdi, %rax
    dec %rdi
    jne 1b
    addq $SPILL, %rsp
    .cfi_adjust_cfa_offset -SPILL
    ret
    .cfi_endproc
END:
    .size LEAF, .-LEAF
    .section .note.GNU-stack,"",@progbits
