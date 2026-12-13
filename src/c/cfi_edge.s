# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Hand-crafted x86-64 CFI edge cases, called from cfi_edge_main.c:
#
#   cfi_signal_caller:  main > cfi_signal_caller > sig_target_entry (offset 0)
#                       > cfi_signal_tramp (.cfi_signal_frame) > spin
#   cfi_reg_ra:         main > cfi_reg_ra (DW_CFA_register %rip in %rbx) > spin
#   cfi_remember_state: main > cfi_remember_state (nested remember/restore) > spin
#   cfi_val_expr:       main > cfi_val_expr (DW_CFA_def_cfa_expression,
#                       DW_CFA_expression, DW_CFA_val_expression) > spin
#   cfi_prologue_loop:  main > cfi_prologue_loop > tiny_leaf (samples in
#                       prologue/epilogue/ret CFI transitions)
#   cfi_val_offset_outer: main > cfi_val_offset_outer > cfi_val_offset_mid
#                         > cfi_val_offset_inner (DW_CFA_val_offset{,_sf}) > spin
#   cfi_deref_size:     main > cfi_deref_size (DW_OP_deref_size 3 and 5) > spin
#   cfi_def_cfa_after_expr: main > cfi_def_cfa_after_expr
#                           (DW_CFA_def_cfa_register after expression) > spin
#   cfi_deep_state:     main > cfi_deep_state (8-deep remember/restore,
#                       32 explicit register rules) > spin

.ifdef DEBUG_FRAME_ONLY
.cfi_sections .debug_frame
.endif

.text

# --- 1. Signal frame whose saved RIP is offset 0 of sig_target_entry ---
# Placed immediately after sig_decoy_before (which has a bogus CFA/undefined RA).
# If an unwinder erroneously applies ip - 1 to a .cfi_signal_frame, it lands at
# the end of sig_decoy_before and diverges instead of unwinding sig_target_entry.
.p2align 4
.type sig_decoy_before, @function
sig_decoy_before:
.cfi_startproc
	.cfi_undefined %rip
	nop
	nop
	nop
	nop
.cfi_endproc
.size sig_decoy_before, .-sig_decoy_before

.globl sig_target_entry
.type sig_target_entry, @function
sig_target_entry:
.cfi_startproc
	# Offset 0 has default CIE state: CFA = rsp + 8, RA = [CFA - 8].
	# Never executed directly; only referenced as the interrupted PC of
	# cfi_signal_tramp.
	ret
.cfi_endproc
.size sig_target_entry, .-sig_target_entry

.type cfi_signal_tramp, @function
cfi_signal_tramp:
.cfi_startproc simple
	.cfi_signal_frame
	# On entry, [rsp] holds the real return address into cfi_signal_caller.
	# Push sig_target_entry as the synthetic interrupted PC; tell CFI that
	# CFA = rsp + 8 (pointing right at [rsp+8], i.e. sig_target_entry's stack)
	# and RA is at [CFA - 8] (= sig_target_entry).
	.cfi_def_cfa %rsp, 8
	.cfi_offset %rip, -8
	leaq sig_target_entry(%rip), %rax
	pushq %rax
	.cfi_def_cfa_offset 8
	.cfi_offset %rip, -8
	# Now [rsp] = sig_target_entry, [rsp+8] = real return address in
	# cfi_signal_caller. Keep 16-byte stack alignment for spin().
	subq $8, %rsp
	.cfi_def_cfa_offset 16
	call spin
	addq $16, %rsp
	.cfi_def_cfa_offset 8
	ret
.cfi_endproc
.size cfi_signal_tramp, .-cfi_signal_tramp

.globl cfi_signal_caller
.type cfi_signal_caller, @function
cfi_signal_caller:
.cfi_startproc
	subq $8, %rsp
	.cfi_adjust_cfa_offset 8
	call cfi_signal_tramp
	addq $8, %rsp
	.cfi_adjust_cfa_offset -8
	ret
.cfi_endproc
.size cfi_signal_caller, .-cfi_signal_caller

# --- 2. Return address saved in another register (DW_CFA_register) ---
.globl cfi_reg_ra
.type cfi_reg_ra, @function
cfi_reg_ra:
.cfi_startproc
	pushq %rbx
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbx, 0
	# Load our return address into %rbx and keep stack 16-byte aligned.
	movq 8(%rsp), %rbx
	.cfi_register %rip, %rbx
	# Only the register holds a valid return address while spin runs.
	movq $0, 8(%rsp)
	call spin
	movq %rbx, 8(%rsp)
	.cfi_restore %rip
	popq %rbx
	.cfi_restore %rbx
	.cfi_adjust_cfa_offset -8
	ret
.cfi_endproc
.size cfi_reg_ra, .-cfi_reg_ra

# --- 3. Nested DW_CFA_remember_state / DW_CFA_restore_state ---
.globl cfi_remember_state
.type cfi_remember_state, @function
cfi_remember_state:
.cfi_startproc
	pushq %rbp
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbp, 0
	pushq %rbx
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbx, 0
	subq $8, %rsp
	.cfi_adjust_cfa_offset 8
	testq %rdi, %rdi
	jnz .Lrem_work
	# Mid-function epilogue wrapped in nested remember/restore state.
	.cfi_remember_state
	addq $8, %rsp
	.cfi_adjust_cfa_offset -8
	.cfi_remember_state
	popq %rbx
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbx
	popq %rbp
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbp
	xorl %eax, %eax
	ret
	.cfi_restore_state
	.cfi_restore_state
.Lrem_work:
	call spin
	addq $8, %rsp
	.cfi_adjust_cfa_offset -8
	popq %rbx
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbx
	popq %rbp
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbp
	ret
.cfi_endproc
.size cfi_remember_state, .-cfi_remember_state

# --- 4. DW_CFA_def_cfa_expression, DW_CFA_expression, DW_CFA_val_expression ---
.globl cfi_val_expr
.type cfi_val_expr, @function
cfi_val_expr:
.cfi_startproc
	pushq %rbp
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbp, 0
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
	pushq %rbx
	subq $8, %rsp
	# Store pointer to CFA (rbp + 16) in [rbp - 16] so we can deref it in
	# DW_CFA_def_cfa_expression.
	leaq 16(%rbp), %rax
	movq %rax, -16(%rbp)
	# DW_CFA_def_cfa_expression (0x0f), len=3:
	#   DW_OP_breg6 (-16) [0x76, 0x70], DW_OP_deref [0x06]
	.cfi_escape 0x0f, 0x03, 0x76, 0x70, 0x06
	# DW_CFA_expression (0x10) for %rbx (reg 3), len=2:
	#   DW_OP_breg6 (-8) [0x76, 0x78]  -> address of saved %rbx
	.cfi_escape 0x10, 0x03, 0x02, 0x76, 0x78
	# DW_CFA_val_expression (0x16) for %r12 (reg 12), len=3:
	#   DW_OP_breg6 (-24) [0x76, 0x68], DW_OP_deref [0x06]
	# The expression yields the saved value, so the unwinder must use it as-is.
	pushq %r12
	subq $8, %rsp
	.cfi_escape 0x16, 0x0c, 0x03, 0x76, 0x68, 0x06
	movq %rbp, %r12
	call spin
	addq $8, %rsp
	popq %r12
	.cfi_restore %r12
	addq $8, %rsp
	popq %rbx
	.cfi_restore %rbx
	popq %rbp
	.cfi_def_cfa %rsp, 8
	.cfi_restore %rbp
	ret
.cfi_endproc
.size cfi_val_expr, .-cfi_val_expr

# --- 5. Hot prologue / epilogue / ret transitions ---
.type tiny_leaf, @function
tiny_leaf:
.cfi_startproc
	pushq %rbp
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbp, 0
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
	subq $16, %rsp
	movq %rdi, -8(%rbp)
	addq $1, -8(%rbp)
	movq -8(%rbp), %rax
	addq $16, %rsp
	popq %rbp
	.cfi_def_cfa %rsp, 8
	.cfi_restore %rbp
	ret
.cfi_endproc
.size tiny_leaf, .-tiny_leaf

.globl cfi_prologue_loop
.type cfi_prologue_loop, @function
cfi_prologue_loop:
.cfi_startproc
	pushq %rbx
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbx, 0
	movq %rdi, %rbx
	xorl %eax, %eax
.Lpro_loop:
	movq %rbx, %rdi
	call tiny_leaf
	decq %rbx
	jnz .Lpro_loop
	popq %rbx
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbx
	ret
.cfi_endproc
.size cfi_prologue_loop, .-cfi_prologue_loop

# The return PC of fde_boundary_leaf is the first byte of a different FDE.
.globl cfi_fde_boundary
.type cfi_fde_boundary, @function
cfi_fde_boundary:
.cfi_startproc
	subq $8, %rsp
	.cfi_adjust_cfa_offset 8
	call fde_boundary_leaf
.cfi_endproc
.size cfi_fde_boundary, .-cfi_fde_boundary

.type cfi_fde_decoy, @function
cfi_fde_decoy:
.cfi_startproc
	.cfi_undefined %rip
	ud2
.cfi_endproc
.size cfi_fde_decoy, .-cfi_fde_decoy

# While sampled in the loop, the return address occupies bytes 4088..4095
# of the stack dump. Neither the leaf nor its caller uses a frame pointer.
.globl cfi_stack_dump
.type cfi_stack_dump, @function
cfi_stack_dump:
.cfi_startproc
	subq $8, %rsp
	.cfi_adjust_cfa_offset 8
	call stack_dump_setup
	addq $8, %rsp
	.cfi_adjust_cfa_offset -8
	ret
.cfi_endproc
.size cfi_stack_dump, .-cfi_stack_dump

.type stack_dump_setup, @function
stack_dump_setup:
.cfi_startproc
	subq $4088, %rsp
	.cfi_adjust_cfa_offset 4088
	movq $0, (%rsp)
.size stack_dump_setup, .-stack_dump_setup

.type stack_dump_leaf, @function
stack_dump_leaf:
.Ldump_loop:
	subq $1, %rdi
	jnz .Ldump_loop
.size stack_dump_leaf, .-stack_dump_leaf

.type stack_dump_finish, @function
stack_dump_finish:
	xorl %eax, %eax
	addq $4088, %rsp
	.cfi_adjust_cfa_offset -4088
	ret
.cfi_endproc
.size stack_dump_finish, .-stack_dump_finish

# --- 6. DW_CFA_val_offset (0x14) and DW_CFA_val_offset_sf (0x15) ---
# Outer uses %rbx as its CFA register; mid recovers outer's %rbx using
# DW_CFA_val_offset (factored +1 -> CFA - 8) and uses %r12 as its own CFA
# register; inner recovers mid's %r12 using DW_CFA_val_offset_sf
# (factored -1 -> CFA + 8). Both registers are zeroed while spin runs.
.type cfi_val_offset_inner, @function
cfi_val_offset_inner:
.cfi_startproc
	pushq %r12
	.cfi_adjust_cfa_offset 8
	xorl %r12d, %r12d
	# DW_CFA_val_offset_sf (0x15), r12 (12), SLEB128 -1 (0x7f):
	# caller %r12 = CFA + (-1) * (-8) = CFA + 8.
	.cfi_escape 0x15, 0x0c, 0x7f
	call spin
	popq %r12
	.cfi_adjust_cfa_offset -8
	.cfi_restore %r12
	ret
.cfi_endproc
.size cfi_val_offset_inner, .-cfi_val_offset_inner

.type cfi_val_offset_mid, @function
cfi_val_offset_mid:
.cfi_startproc
	pushq %rbx
	.cfi_adjust_cfa_offset 8
	xorl %ebx, %ebx
	# DW_CFA_val_offset (0x14), rbx (3), ULEB128 1:
	# caller %rbx = CFA + 1 * (-8) = CFA - 8.
	.cfi_escape 0x14, 0x03, 0x01
	pushq %r12
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r12, 0
	subq $8, %rsp
	.cfi_adjust_cfa_offset 8
	leaq 8(%rsp), %r12
	.cfi_def_cfa %r12, 24
	call cfi_val_offset_inner
	addq $8, %rsp
	popq %r12
	.cfi_def_cfa %rsp, 16
	.cfi_restore %r12
	popq %rbx
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbx
	ret
.cfi_endproc
.size cfi_val_offset_mid, .-cfi_val_offset_mid

.globl cfi_val_offset_outer
.type cfi_val_offset_outer, @function
cfi_val_offset_outer:
.cfi_startproc
	pushq %rbx
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbx, 0
	subq $16, %rsp
	.cfi_adjust_cfa_offset 16
	leaq -8(%rsp), %rbx
	.cfi_def_cfa %rbx, 40
	call cfi_val_offset_mid
	addq $16, %rsp
	popq %rbx
	.cfi_def_cfa %rsp, 8
	.cfi_restore %rbx
	ret
.cfi_endproc
.size cfi_val_offset_outer, .-cfi_val_offset_outer

# --- 7. DW_OP_deref_size with widths 3 and 5 (high bytes set to 0xff) ---
.globl cfi_deref_size
.type cfi_deref_size, @function
cfi_deref_size:
.cfi_startproc
	pushq %rbp
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbp, 0
	movq %rsp, %rbp
	.cfi_def_cfa_register %rbp
	subq $16, %rsp
	movabsq $0xffffffffff000010, %rax
	movq %rax, -8(%rbp)
	movabsq $0xffffff0000000010, %rax
	movq %rax, -16(%rbp)
	# CFA = %rbp + deref_size(%rbp - 8, 3) + deref_size(%rbp - 16, 5) - 16
	#     = %rbp + 16 + 16 - 16 = %rbp + 16.
	# DW_CFA_def_cfa_expression (0x0f), len=14 (0x0e):
	#   DW_OP_breg6 0 [0x76, 0x00]
	#   DW_OP_breg6 -8 [0x76, 0x78], DW_OP_deref_size 3 [0x94, 0x03], DW_OP_plus [0x22]
	#   DW_OP_breg6 -16 [0x76, 0x70], DW_OP_deref_size 5 [0x94, 0x05], DW_OP_plus [0x22]
	#   DW_OP_lit16 [0x40], DW_OP_minus [0x1c]
	.cfi_escape 0x0f, 0x0e, 0x76, 0x00, 0x76, 0x78, 0x94, 0x03, 0x22, 0x76, 0x70, 0x94, 0x05, 0x22, 0x40, 0x1c
	call spin
	addq $16, %rsp
	popq %rbp
	.cfi_def_cfa %rsp, 8
	.cfi_restore %rbp
	ret
.cfi_endproc
.size cfi_deref_size, .-cfi_deref_size

# --- 8. DW_CFA_def_cfa_register after DW_CFA_def_cfa_expression ---
# Preserving the previous CFA offset (16) recovers main; resetting it to 0 fails.
.globl cfi_def_cfa_after_expr
.type cfi_def_cfa_after_expr, @function
cfi_def_cfa_after_expr:
.cfi_startproc
	pushq %rbp
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbp, 0
	movq %rsp, %rbp
	.cfi_def_cfa %rbp, 16
	# Switch to an equivalent CFA expression, then back with def_cfa_register.
	.cfi_escape 0x0f, 0x02, 0x76, 0x10
	nop
	.cfi_escape 0x0d, 0x06
	call spin
	popq %rbp
	.cfi_def_cfa %rsp, 8
	.cfi_restore %rbp
	ret
.cfi_endproc
.size cfi_def_cfa_after_expr, .-cfi_def_cfa_after_expr

# --- 9. 8-deep remember_state/restore_state and 32 explicit register rules ---
.globl cfi_deep_state
.type cfi_deep_state, @function
cfi_deep_state:
.cfi_startproc
	pushq %rbp
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbp, 0
	pushq %rbx
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %rbx, 0
	pushq %r12
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r12, 0
	pushq %r13
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r13, 0
	pushq %r14
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r14, 0
	pushq %r15
	.cfi_adjust_cfa_offset 8
	.cfi_rel_offset %r15, 0
	subq $8, %rsp
	.cfi_adjust_cfa_offset 8
	# Add explicit same_value rules across caller-saved GPRs and XMM0..15 (32 rules total).
	.cfi_same_value %rax
	.cfi_same_value %rdx
	.cfi_same_value %rcx
	.cfi_same_value %rsi
	.cfi_same_value %rdi
	.cfi_same_value %r8
	.cfi_same_value %r9
	.cfi_same_value %r10
	.cfi_same_value %r11
	.cfi_same_value %xmm0
	.cfi_same_value %xmm1
	.cfi_same_value %xmm2
	.cfi_same_value %xmm3
	.cfi_same_value %xmm4
	.cfi_same_value %xmm5
	.cfi_same_value %xmm6
	.cfi_same_value %xmm7
	.cfi_same_value %xmm8
	.cfi_same_value %xmm9
	.cfi_same_value %xmm10
	.cfi_same_value %xmm11
	.cfi_same_value %xmm12
	.cfi_same_value %xmm13
	.cfi_same_value %xmm14
	.cfi_same_value %xmm15
	testq %rdi, %rdi
	jnz .Ldeep_work
	.cfi_remember_state
	.cfi_adjust_cfa_offset -8
	.cfi_remember_state
	.cfi_adjust_cfa_offset -8
	.cfi_remember_state
	.cfi_adjust_cfa_offset -8
	.cfi_remember_state
	.cfi_adjust_cfa_offset -8
	.cfi_remember_state
	.cfi_adjust_cfa_offset -8
	.cfi_remember_state
	.cfi_adjust_cfa_offset -8
	.cfi_remember_state
	.cfi_adjust_cfa_offset -8
	.cfi_remember_state
	.cfi_undefined %rip
	ud2
	.cfi_restore_state
	.cfi_restore_state
	.cfi_restore_state
	.cfi_restore_state
	.cfi_restore_state
	.cfi_restore_state
	.cfi_restore_state
	.cfi_restore_state
.Ldeep_work:
	call spin
	addq $8, %rsp
	.cfi_adjust_cfa_offset -8
	popq %r15
	.cfi_adjust_cfa_offset -8
	.cfi_restore %r15
	popq %r14
	.cfi_adjust_cfa_offset -8
	.cfi_restore %r14
	popq %r13
	.cfi_adjust_cfa_offset -8
	.cfi_restore %r13
	popq %r12
	.cfi_adjust_cfa_offset -8
	.cfi_restore %r12
	popq %rbx
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbx
	popq %rbp
	.cfi_adjust_cfa_offset -8
	.cfi_restore %rbp
	ret
.cfi_endproc
.size cfi_deep_state, .-cfi_deep_state

.section .note.GNU-stack,"",@progbits
