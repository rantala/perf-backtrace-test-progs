# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Standalone RV64 Zcmp fixture. No RV64GC loader or libc (Zcd conflicts
# with Zcmp). Mark the raw encoding fallback for older assemblers that
# cannot declare Zcmp in Tag_RISCV_arch.

#ifdef ZCMP_RAW
.equ riscv_zcmp_untagged, 1
#endif

.text
.globl _start
.type _start, @function
_start:
.cfi_startproc
	.cfi_undefined ra
	li s0, 42
	li a0, 200000000
	jal ra, riscv_zcmp
	addi a0, s0, -42		# exit zero if cm.popret restored s0
	li a7, 93			# Linux exit
	ecall
.cfi_endproc
.size _start, .-_start

# No CFI. Unlike a conventional frame record, s0 is at CFA-8 and ra
# at CFA-16. Clear s0 to rule out following a live frame pointer.
.globl riscv_zcmp
.type riscv_zcmp, @function
riscv_zcmp:
	.insn 2, 0xb852			# cm.push {ra,s0}, -16
	li s0, 0
	jal ra, spin
	.insn 2, 0xbe52			# cm.popret {ra,s0}, 16
.size riscv_zcmp, .-riscv_zcmp

.globl spin
.type spin, @function
spin:
.cfi_startproc
	addi a0, a0, -1
	bnez a0, spin
	ret
.cfi_endproc
.size spin, .-spin

.section .note.GNU-stack,"",@progbits
