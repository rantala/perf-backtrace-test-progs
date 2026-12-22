/* SPDX-License-Identifier: MIT */
/* Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com> */

PHDRS {
	headers PT_LOAD FILEHDR PHDRS FLAGS(4);
	code PT_LOAD FLAGS(5);
	unwind PT_GNU_EH_FRAME FLAGS(4);
	note PT_NOTE FLAGS(4);
	stack PT_GNU_STACK FLAGS(6);
}

SECTIONS {
	. = 0x400000 + SIZEOF_HEADERS;
	.note.gnu.build-id : { *(.note.gnu.build-id) } :headers :note
	.eh_frame_hdr : { *(.eh_frame_hdr); . += eh_hdr_pad; } :headers :unwind
	.eh_frame : { *(.eh_frame) } :headers
	/* Keep the file small even when text is mapped more than 4 GiB away. */
	.text text_base : AT(0x401000) { *(.text) } :code
}
