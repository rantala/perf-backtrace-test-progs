# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Initialize x18 before calling any instrumented code.
.bss
.balign 16
shadow_stack:
	.skip 4096

.text
.globl _start
.type _start, @function
_start:
	.cfi_startproc
	.cfi_undefined x30
	adrp x18, shadow_stack
	add x18, x18, :lo12:shadow_stack
	bl scs_clang
	mov x0, #0
	mov x8, #93
	svc #0
	.cfi_endproc
.size _start, .-_start

# Previous x18 = x18 - 8. Only the return address needs a dereference.
.globl scs_ra_only
.type scs_ra_only, @function
scs_ra_only:
	.cfi_startproc
	str x30, [x18], #8
	.cfi_escape 0x16, 0x12, 0x02, 0x82, 0x78
	.cfi_escape 0x10, 0x1e, 0x02, 0x82, 0x78
	bl scs_leaf
	ldr x30, [x18, #-8]!
	.cfi_restore x18
	.cfi_restore x30
	ret
	.cfi_endproc
.size scs_ra_only, .-scs_ra_only

.section .note.GNU-stack,"",@progbits
