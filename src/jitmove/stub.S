/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com> */

	.section .rodata.jitmove,"a",@progbits
	.balign 8
	.globl jitmove_image, jitmove_code_end
	.globl jitmove_eh_frame, jitmove_eh_frame_hdr, jitmove_image_end
jitmove_image:
	endbr64
	sub $128, %rsp
.Lloop:
	sub $1, %rdi
	jne .Lloop
	add $128, %rsp
.Lstack_restored:
	ret
jitmove_code_end:

	/* perf inject places .eh_frame immediately after the aligned code. */
	.balign 8
jitmove_eh_frame:
.Lcie:
	.long .Lcie_end - .Lcie_body
.Lcie_body:
	.long 0			/* CIE ID */
	.byte 1			/* CIE version */
	.asciz "zR"
	.uleb128 1		/* Code alignment */
	.sleb128 -8		/* Data alignment */
	.byte 16		/* Return address register (RIP) */
	.uleb128 1
	.byte 0x1b		/* FDE encoding: pcrel | sdata4 */
	.byte 0x0c, 7, 8	/* DW_CFA_def_cfa rsp, 8 */
	.byte 0x90, 1		/* DW_CFA_offset rip, -8 */
	.balign 8, 0
.Lcie_end:

.Lfde:
	.long .Lfde_end - .Lfde_body
.Lfde_body:
	.long . - .Lcie		/* CIE pointer */
	.long jitmove_image - .
	.long jitmove_code_end - jitmove_image
	.uleb128 0		/* No FDE augmentation data */
	.byte 0x40 + (.Lloop - jitmove_image)	/* DW_CFA_advance_loc */
	.byte 0x0e				/* DW_CFA_def_cfa_offset */
	.uleb128 136
	.byte 0x40 + (.Lstack_restored - .Lloop)
	.byte 0x0e, 8
	.balign 8, 0
.Lfde_end:
	.long 0			/* .eh_frame terminator */

jitmove_eh_frame_hdr:
	.byte 1, 0x1b, 0x03, 0x3b	/* Version and pointer/count/table encodings */
	.long jitmove_eh_frame - .
	.long 1
	.long jitmove_image - jitmove_eh_frame_hdr
	.long .Lfde - jitmove_eh_frame_hdr
jitmove_image_end:

	.section .note.GNU-stack,"",@progbits
