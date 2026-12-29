# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
# Zero-length FDEs in .text.unlikely so mold emits trailing (i32::MAX, 0)
# tombstones in .eh_frame_hdr.

.section .text.unlikely,"ax",@progbits
.p2align 4
empty_cold_0: .cfi_startproc; .cfi_endproc
empty_cold_1: .cfi_startproc; .cfi_endproc
empty_cold_2: .cfi_startproc; .cfi_endproc
empty_cold_3: .cfi_startproc; .cfi_endproc
empty_cold_4: .cfi_startproc; .cfi_endproc
empty_cold_5: .cfi_startproc; .cfi_endproc
empty_cold_6: .cfi_startproc; .cfi_endproc
empty_cold_7: .cfi_startproc; .cfi_endproc

.section .note.GNU-stack,"",@progbits
