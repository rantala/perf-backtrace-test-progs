# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Valid 8-byte-aligned ELF64 GNU build-ID note (p_align = sh_addralign = 8).
# Header (12 bytes) + "GNU\0" (4 bytes) = 16 bytes (8-byte aligned), followed
# by a 20-byte build ID padded to 24 bytes (total 40 bytes).

.section .note.align8.build-id,"a",@note
.p2align 3
	.long 4                   # n_namesz ("GNU\0")
	.long 20                  # n_descsz (20-byte build ID)
	.long 3                   # NT_GNU_BUILD_ID
	.asciz "GNU"
	.p2align 3
#ifdef ALIGN8_DSO
	.byte 0xa8, 0xd5, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06
	.byte 0x07, 0x08, 0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e
	.byte 0x0f, 0x10, 0x11, 0x12
#else
	.byte 0xa8, 0xe5, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26
	.byte 0x27, 0x28, 0x29, 0x2a, 0x2b, 0x2c, 0x2d, 0x2e
	.byte 0x2f, 0x30, 0x31, 0x32
#endif
	.p2align 3

.section .note.GNU-stack,"",@progbits
