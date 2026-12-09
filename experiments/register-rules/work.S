/* Each of the two outer frames has its own live CFA register. */
.text
.globl outer_frame
.type outer_frame,@function
outer_frame:
.cfi_startproc
	pushq %r12
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r12, 0
	leaq 16(%rsp), %r12
	.cfi_def_cfa %r12, 0
	call middle_frame
	.cfi_def_cfa %rsp, 16
	popq %r12
	.cfi_adjust_cfa_offset -8
	.cfi_restore %r12
	ret
.cfi_endproc
.size outer_frame, .-outer_frame

.type middle_frame,@function
middle_frame:
.cfi_startproc
	pushq %r13
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r13, 0
	leaq 16(%rsp), %r13
	.cfi_def_cfa %r13, 0
	call shuffle_frame
	.cfi_def_cfa %rsp, 16
	popq %r13
	.cfi_adjust_cfa_offset -8
	.cfi_restore %r13
	ret
.cfi_endproc
.size middle_frame, .-middle_frame

.type shuffle_frame,@function
shuffle_frame:
.cfi_startproc
#if MODE == 1
	/* Both recovery rules read the incoming register file. */
	xchgq %r12,%r13
	.cfi_register %r12, %r13
	.cfi_register %r13, %r12
#elif MODE == 5 || MODE == 6
	/* One side of the swap comes from a stack slot, the other from a
	   register. MODE 5 uses the lower register as the source. */
#if MODE == 5
	pushq %r12
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r12, 0
#else
	pushq %r13
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r13, 0
#endif
	subq $8,%rsp
	.cfi_adjust_cfa_offset 8
	xchgq %r12,%r13
#if MODE == 5
	.cfi_register %r13, %r12
#else
	.cfi_register %r12, %r13
#endif
#elif MODE >= 2
	pushq %r12
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r12,0
	pushq %r13
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r13,0
	xorl %r12d,%r12d
	xorl %r13d,%r13d
#endif
	subq $8,%rsp
	.cfi_adjust_cfa_offset 8
#if MODE == 3
	/* Locations: saved r12 at [rsp+16], saved r13 at [rsp+8]. */
	.cfi_escape 0x10,12,2,0x77,16
	.cfi_escape 0x10,13,2,0x77,8
#elif MODE == 4
	/* Values: same locations and a DW_OP_deref in each expression. */
	.cfi_escape 0x16,12,3,0x77,16,6
	.cfi_escape 0x16,13,3,0x77,8,6
#endif
	call leaf
	addq $8,%rsp
	.cfi_adjust_cfa_offset -8
#if MODE == 1
	xchgq %r12,%r13
	.cfi_restore %r12
	.cfi_restore %r13
#elif MODE == 5 || MODE == 6
	xchgq %r12,%r13
	.cfi_restore %r12
	.cfi_restore %r13
	addq $16,%rsp
	.cfi_adjust_cfa_offset -16
#elif MODE >= 2
	.cfi_offset %r12, -16
	.cfi_offset %r13, -24
	popq %r13
	.cfi_adjust_cfa_offset -8
	.cfi_restore %r13
	popq %r12
	.cfi_adjust_cfa_offset -8
	.cfi_restore %r12
#endif
	ret
.cfi_endproc
.size shuffle_frame, .-shuffle_frame
.section .note.GNU-stack,"",@progbits
