/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com> */

	.section .rodata.jitmove,"a",@progbits
	.balign 8
	.macro spin name, frame
	.globl \name\()_image, \name\()_loop, \name\()_code_end
\name\()_image:
	endbr64
	sub $\frame, %rsp
\name\()_loop:
	sub $1, %rdi
	jne \name\()_loop
	add $\frame, %rsp
\name\()_stack_restored:
	ret
\name\()_code_end:
	.endm

	spin jitmove, 128
	.globl jitmove_eh_frame, jitmove_eh_frame_hdr, jitmove_image_end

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
	.byte 0x40 + (jitmove_loop - jitmove_image)	/* DW_CFA_advance_loc */
	.byte 0x0e				/* DW_CFA_def_cfa_offset */
	.uleb128 136
	.byte 0x40 + (jitmove_stack_restored - jitmove_loop)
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

	/* Same instruction boundaries, different stack depth and no CFI. */
	spin jitreuse, 256

	.section .note.GNU-stack,"",@progbits
