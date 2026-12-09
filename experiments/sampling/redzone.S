    .text
    .globl rz_frame
    .type rz_frame,@function
rz_frame:
    .cfi_startproc
    subq $8, %rsp
    .cfi_adjust_cfa_offset 8
    movq 8(%rsp), %rax
    movq %rax, SAVE_SLOT(%rsp)
    .cfi_offset %rip,(SAVE_SLOT - 16)
    movq $0, 8(%rsp)
    xorl %eax, %eax
    int3
    .globl rz_probe
rz_probe:
    nop
    movq SAVE_SLOT(%rsp), %rax
    movq %rax, 8(%rsp)
    .cfi_offset %rip,-8
    addq $8, %rsp
    .cfi_adjust_cfa_offset -8
    ret
    .cfi_endproc
    .size rz_frame,.-rz_frame
    .section .note.GNU-stack,"",@progbits
