# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# A frame whose CIE names search_personality (src/unwinder/workload.c) through
# an indirect pc-relative pointer, the "zPR" form C++ frames use for
# __gxx_personality_v0.

.text
.globl personality_frame
.type personality_frame, @function
personality_frame:
	.cfi_startproc
	.cfi_personality 0x9b, .Lpersonality_ref	# indirect | pcrel | sdata4
	subq $8, %rsp
	.cfi_def_cfa_offset 16
	call raise_inner
	addq $8, %rsp
	.cfi_def_cfa_offset 8
	ret
	.cfi_endproc
.size personality_frame, .-personality_frame

.section .data.rel.ro,"aw"
.p2align 3
.Lpersonality_ref:
	.quad search_personality

.section .note.GNU-stack,"",@progbits
