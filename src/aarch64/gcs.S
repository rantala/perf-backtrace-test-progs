# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Guarded control stack. gcsstr writes the return address to the GCS,
# which is not in the ordinary stack dump. qemu-aarch64 without GCS
# raises SIGILL on the instruction, so the offline check is the bytes.

.text
.globl _start
.type _start, @function
_start:
	mov x0, #0
	mov x8, #93
	bl gcs_frame
	svc #0
.size _start, .-_start

.globl gcs_frame
.type gcs_frame, @function
gcs_frame:
	gcsstr x30, [sp]
	ret
.size gcs_frame, .-gcs_frame

.section .note.GNU-stack,"",@progbits
