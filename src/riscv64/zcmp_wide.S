# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# RV64 Zcmp frame for {ra, s0-s11} (rlist 15, 112 bytes). Uses cm.pop and
# cm.popretz, not only cm.popret. No RV64GC libc: Zcmp reuses Zcd encodings.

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
	li s11, 7
	li a0, 200000000
	jal ra, riscv_zcmp_wide
	addi t0, s0, -42
	bnez t0, 1f
	addi a0, s11, -7		# exit zero if both registers were restored
	j 2f
1:
	li a0, 1
2:
	li a7, 93
	ecall
.cfi_endproc
.size _start, .-_start

# No CFI. s0 and s11 are cleared so a saved-register walk has to use the
# push slots. cm.pop restores them, then the second push/popretz returns.
.globl riscv_zcmp_wide
.type riscv_zcmp_wide, @function
riscv_zcmp_wide:
	.insn 2, 0xb8f2			# cm.push {ra,s0-s11}, -112
	li s0, 0
	li s11, 0
	li a0, 200000000
	jal ra, spin
	.insn 2, 0xbaf2			# cm.pop {ra,s0-s11}, 112
	.insn 2, 0xb8f2			# cm.push {ra,s0-s11}, -112
	li s0, 0
	li s11, 0
	li a0, 200000000
	jal ra, spin
	.insn 2, 0xbcf2			# cm.popretz {ra,s0-s11}, 112
.size riscv_zcmp_wide, .-riscv_zcmp_wide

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
