# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Build all test program variants into bin/.
#
# C variants are named <program>-<compiler>-<flags>, e.g. c-gcc-O2 or
# corner-clang-Oz. Most dynamic c-* variants use libwork-<variant>.so built
# with the same flags, found through an $ORIGIN rpath. The corner-* variants
# dlopen() libplugin-a.so and libplugin-b.so.

BIN := bin
GO ?= $(shell command -v go || echo /usr/local/go/bin/go)
GCCGO ?= gccgo
GCCGO_LINKER ?= gold
OCAMLOPT ?= ocamlopt
GHC ?= ghc
SWIFTC ?= swiftc
UPX ?= upx
MUSL_CC ?= musl-gcc
AARCH64_CC ?= gcc
CROSS_AARCH64_CC ?= aarch64-linux-gnu-gcc
CROSS_RISCV64_CC ?= riscv64-linux-gnu-gcc
CROSS_RISCV32_CC ?= $(shell command -v riscv32-linux-gnu-gcc >/dev/null && echo riscv32-linux-gnu-gcc || echo "clang --target=riscv32-linux-gnu -fuse-ld=lld")
CROSS_ARMHF_CC ?= arm-linux-gnueabihf-gcc
CROSS_S390X_CC ?= s390x-linux-gnu-gcc
CROSS_LOONGARCH64_CC ?= loongarch64-linux-gnu-gcc
CROSS_PPC64LE_CC ?= powerpc64le-linux-gnu-gcc
CROSS_OBJCOPY ?= $(LLVM_OBJCOPY)
M32 ?= -m32
OBJCOPY ?= objcopy
STRIP ?= strip
XZ ?= xz
LLVM_BOLT ?= llvm-bolt
LLVM_MC ?= llvm-mc
LLVM_OBJCOPY ?= llvm-objcopy
LLVM_DWP ?= llvm-dwp
LLVM_DWARFDUMP ?= llvm-dwarfdump
LLVM_SYMBOLIZER ?= llvm-symbolizer
LD_LLD ?= ld.lld

NOCFI := -fno-asynchronous-unwind-tables -fno-unwind-tables
FP    := -fno-omit-frame-pointer -mno-omit-leaf-frame-pointer

GCC_OPTS   := O0 O1 O2 O3 Os Og
CLANG_OPTS := O0 O1 O2 O3 Os Oz
CC_MATRIX  := $(addprefix gcc-,$(GCC_OPTS)) $(addprefix clang-,$(CLANG_OPTS))

LINKERS := gold lld mold
C_SPECIAL := gcc-O2-fp gcc-O2-nopie gcc-O2-debugframe gcc-O2-debugframe-split \
	     gcc-O2-debugframe-gz gcc-O2-fp-nocfi gcc-O2-lto clang-O2-lto \
	     $(addprefix gcc-O2-,$(LINKERS)) gcc-O2-debugframe-mold
CORNER_SPECIAL := gcc-O2-fp gcc-O2-debugframe gcc-O2-fp-nocfi gcc-O2-mold

C_NAMES      := $(addprefix c-,$(CC_MATRIX) $(C_SPECIAL)) c-gcc-O2-static \
		c-gcc-O2-static-mold
CORNER_NAMES := $(addprefix corner-,$(CC_MATRIX) $(CORNER_SPECIAL))
CPP_NAMES    := $(foreach c,gcc clang,$(foreach o,O0 O1 O2 O3 Os,cpp-$(c)-$(o)))
RUST_NAMES   := rust-debug rust-release rust-opt1 rust-opts rust-lto rust-release-fp
GO_NAMES     := go go-noopt gocgo

ALL := $(addprefix $(BIN)/,$(C_NAMES) $(CORNER_NAMES) $(CPP_NAMES) $(RUST_NAMES) $(GO_NAMES))

SECTIONLESS := $(addprefix $(BIN)/c-gcc-O2-sectionless-,bfd mold)
SSTRIP_CASES := $(addprefix $(BIN)/c-gcc-O2-sstrip-,lld static)
STATIC_HDR := $(addprefix $(BIN)/c-gcc-O2-static-hdr-,bfd gold lld)
MOLD_SPLIT := $(BIN)/c-gcc-O2-debugframe-mold-split
MOLD_OBJCOPY := $(BIN)/c-gcc-O2-debugframe-mold-objcopy
ICF := $(addprefix $(BIN)/icf-clang-,control gold lld mold)
CFI_MIXED := $(addprefix $(BIN)/c-gcc-O2-cfi-,exe dso)
NONZERO_BASE := $(addprefix $(BIN)/c-gcc-O2-base-,exe dso)
CFI_BRIDGES := $(addprefix $(BIN)/cfi-bridge-,control fp frameless)
CFI_DEBUG_BRIDGES := $(addprefix $(BIN)/cfi-debug-bridge-,eh both hole side)
DWP_MIXED := $(BIN)/dwp-mixed $(BIN)/dwp-mixed.dwp $(BIN)/dwp-mixed-loose
REALIGN_CASES := $(BIN)/cfi-realign $(BIN)/cfi-realign-control
FP_CHAINS := $(BIN)/fp-chain $(BIN)/fp-chain-control
FP_STRIDES := $(addprefix $(BIN)/fp-stride-,limit over control)
FP_ALTSTACK := $(BIN)/fp-altstack $(BIN)/fp-altstack-control
FDE_CASES := $(addprefix $(BIN)/fde-,overlap nested nested-control nested-nohdr-inner nested-nohdr-outer zero-range)
EH_HDR_PATCHED := $(addprefix $(BIN)/eh-hdr-,unsorted short long version pcrel datarel tombstone)
EH_TOMBSTONE_CASES := $(BIN)/eh-tombstone-control $(BIN)/eh-tombstone-far
FRAME_ALIASES := $(BIN)/alias-zero $(BIN)/alias-sized
FRAME_LLD := $(addprefix $(BIN)/frame-lld-,near id32 wide far)
SAME_ADDRESS := $(addprefix $(BIN)/same-address-,a b debugframe-a debugframe-b)
EH_CONTAINER_CASES := $(addprefix $(BIN)/,eh-split-phdr-control eh-split-phdr-sstrip eh-omit-table cfi-dwarf64 \
	eh-hdr-control) $(EH_HDR_PATCHED) $(EH_TOMBSTONE_CASES)
UPROBE_CASES := $(BIN)/uprobe-workload $(BIN)/uprobe-workload-lld
COMPACT_MOLD := $(addprefix $(BIN)/compact-mold-,control compact split compact-split)
MOLD_CASES := $(COMPACT_MOLD) $(BIN)/compact-mold-split.dbg $(BIN)/compact-mold-compact-split.dbg \
	$(BIN)/uprobe-workload-mold $(BIN)/c-gcc-O2-xonly-mold $(BIN)/eh-mold-empty-fde
EXEC_REPLACE := $(addprefix $(BIN)/exec-replace-,before after nohdr-before nohdr-after)
SECOND_RX := $(addprefix $(BIN)/second-rx-,segment control)
UNWIND_CORNERS := $(addprefix $(BIN)/,cfi-register-swap cfi-register-stack namespace-hops ffi-callback)
M32_CORNER := $(addprefix $(BIN)/corner-,gcc-O2-m32 clang-O2-m32 gcc-O2-fp-m32)
M32_CASES := $(M32_CORNER) $(addprefix $(BIN)/,c-gcc-O2-m32 c-clang-O2-m32 c-gcc-O2-fp-m32 \
	c-gcc-O2-debugframe-m32 c-gcc-O2-debugframe-split-m32 c-gcc-O2-debugframe-gz-m32 \
	edge-m32 datarel-m32)
PAC_PROGRAMS := $(addprefix $(BIN)/pac-aarch64-,control exe dso)
PAC_LIBS := $(addprefix $(BIN)/libpac-,unsigned.so signed.so)
CROSS_ARCHES := aarch64 riscv64 armhf s390x loongarch64 ppc64le
TOOLCHAIN_CASES := $(addprefix $(BIN)/,c-gcc-O2-debugframe-zlib-gnu \
	c-clang-O2-fp c-gcc-O2-debugframe-zstd c-gcc-O2-debugframe-dwarf4 c-gcc-O2-debugframe-dwarf5 \
	c-gcc-O2-stripped c-gcc-O2-minidebuginfo c-gcc-O2-align8-buildid \
	c-gcc-O2-no-eh-frame-hdr c-gcc-O2-static-pie \
	c-clang-O2-lld c-clang-O2-gas c-clang-O2-bbsections \
	corner-gcc-O2-stackclash \
	frame-sframe-mixed frame-sframe-only \
	cfi-edge cfi-edge-debugframe cfi-expr-edge cfi-expr-edge-split cfi-encoding-edge cfi-pcrel-sleb cfi-reg-expr noreturn-end inlines-cpp cfi-cycle cfi-setloc-debugframe cfi-sized-aug \
	fallback-edge dynamic-corner noncontig-dso dso-reuse sig-nested cache-stress exec-self \
	libgcc-unwind ifunc-lazy apx-edge shstk-edge splitstack-gcc-control splitstack-gcc clone-after jitmove) \
	$(UPROBE_CASES) $(MOLD_CASES) \
	$(SECTIONLESS) $(SSTRIP_CASES) $(STATIC_HDR) $(MOLD_SPLIT) $(MOLD_SPLIT).dbg \
	$(MOLD_OBJCOPY) $(MOLD_OBJCOPY).debug $(ICF) $(CFI_MIXED) $(NONZERO_BASE) $(CFI_BRIDGES) \
	$(CFI_DEBUG_BRIDGES) $(DWP_MIXED) $(FDE_CASES) $(EH_CONTAINER_CASES) $(FRAME_LLD) $(FRAME_ALIASES) $(REALIGN_CASES) $(FP_CHAINS) $(FP_STRIDES) $(FP_ALTSTACK) $(EXEC_REPLACE) $(SECOND_RX)

all: $(ALL)

toolchain-cases: $(TOOLCHAIN_CASES) $(UNWIND_CORNERS)

m32-cases: $(M32_CASES)

check-m32-cases: m32-cases
	python3 tools/check_m32.py $(BIN)
	python3 tools/check_cross.py $(BIN) m32

check-cases: $(UNWIND_CORNERS) $(addprefix $(BIN)/,c-gcc-O2 c-clang-O2 c-gcc-O2-fp c-clang-O2-fp corner-gcc-O2 corner-clang-O2 \
	c-gcc-O2-align8-buildid cfi-cycle cfi-edge cfi-edge-debugframe cfi-expr-edge cfi-expr-edge-split cfi-encoding-edge cfi-pcrel-sleb cfi-reg-expr noreturn-end inlines-cpp cfi-setloc-debugframe \
	cfi-sized-aug fallback-edge dynamic-corner noncontig-dso dso-reuse sig-nested cache-stress exec-self cpp-gcc-O2 cpp-clang-O2 nofile \
	libgcc-unwind ifunc-lazy apx-edge shstk-edge clone-after jitmove) $(UPROBE_CASES) $(NONZERO_BASE) \
	$(CFI_BRIDGES) $(CFI_DEBUG_BRIDGES) $(DWP_MIXED) $(FDE_CASES) $(EH_CONTAINER_CASES) $(FRAME_LLD) $(FRAME_ALIASES) $(SAME_ADDRESS) $(REALIGN_CASES) $(FP_CHAINS) $(FP_STRIDES) $(FP_ALTSTACK) $(EXEC_REPLACE) $(SECOND_RX)
	python3 tools/check_cases.py $(BIN)

# Flags by variant, without the program prefix.
$(foreach o,$(GCC_OPTS),$(eval CFLAGS-gcc-$(o) := -$(o) -g))
$(foreach o,$(CLANG_OPTS),$(eval CFLAGS-clang-$(o) := -$(o) -g))
CFLAGS-musl-O2                 := $(CFLAGS-gcc-O2)
CFLAGS-gcc-O2-fp               := -O2 -g $(FP)
CFLAGS-clang-O2-fp             := -O2 -g $(FP)
CFLAGS-gcc-O2-nopie            := -O2 -g
LDFLAGS-gcc-O2-nopie           := -no-pie
CFLAGS-gcc-O2-debugframe       := -O2 -g $(NOCFI)
# .debug_frame only in a separate file found through .gnu_debuglink
CFLAGS-gcc-O2-debugframe-split := -O2 -g $(NOCFI)
# .debug_frame in a SHF_COMPRESSED (zlib) section
CFLAGS-gcc-O2-debugframe-gz    := -O2 -g -gz $(NOCFI)
CFLAGS-gcc-O2-fp-nocfi         := -O2 -g0 $(FP) $(NOCFI)
CFLAGS-gcc-O2-lto              := -O2 -g -flto
CFLAGS-clang-O2-lto            := -O2 -g -flto
LDFLAGS-clang-O2-lto           := -fuse-ld=lld
# Other linkers: lld and mold map the text with p_vaddr != p_offset, gold
# puts it in the first segment.
$(foreach l,$(LINKERS),$(eval CFLAGS-gcc-O2-$(l) := -O2 -g))
$(foreach l,$(LINKERS),$(eval LDFLAGS-gcc-O2-$(l) := -fuse-ld=$(l)))
CFLAGS-gcc-O2-debugframe-mold  := -O2 -g $(NOCFI)
LDFLAGS-gcc-O2-debugframe-mold := -fuse-ld=mold

CFLAGS-gcc-O2-debugframe-zlib-gnu := -O2 -g $(NOCFI)
CFLAGS-gcc-O2-debugframe-zstd     := -O2 -g $(NOCFI)
CFLAGS-gcc-O2-debugframe-dwarf4   := -O2 -gdwarf-4 -Wa,--gdwarf-cie-version=3 $(NOCFI)
CFLAGS-gcc-O2-debugframe-dwarf5   := -O2 -gdwarf-5 -Wa,--gdwarf-cie-version=4 $(NOCFI)
CFLAGS-gcc-O2-stripped            := -O2 -g
POST-gcc-O2-stripped              := $(STRIP) --strip-all
CFLAGS-gcc-O2-minidebuginfo       := -O2 -g
MINIDEBUG-gcc-O2-minidebuginfo    := 1
CFLAGS-gcc-O2-stackclash          := -O2 -g -fstack-clash-protection
COMPRESS-gcc-O2-debugframe-zlib-gnu := $(OBJCOPY) --compress-debug-sections=zlib-gnu
# Force compression even in the DSO, where the compressed section is larger.
COMPRESS-gcc-O2-debugframe-zstd := $(LLVM_OBJCOPY) --compress-sections=.debug_frame=zstd
CFLAGS-gcc-O2-no-eh-frame-hdr := -O2 -g
LDFLAGS-gcc-O2-no-eh-frame-hdr := -Wl,--no-eh-frame-hdr
CFLAGS-clang-O2-lld        := -O2 -g
CFLAGS-clang-O2-gas        := -O2 -g -fno-integrated-as
CFLAGS-clang-O2-bbsections := -O2 -g -fbasic-block-sections=all
$(foreach v,lld gas bbsections,$(eval LDFLAGS-clang-O2-$(v) := -fuse-ld=lld))

# 32-bit x86 programs and libraries.
CFLAGS-gcc-O2-m32    = -O2 -g $(M32)
CFLAGS-clang-O2-m32  = -O2 -g $(M32)
CFLAGS-gcc-O2-fp-m32 = -O2 -g $(FP) $(M32)
CFLAGS-gcc-O2-debugframe-m32       = $(CFLAGS-gcc-O2-debugframe) $(M32)
CFLAGS-gcc-O2-debugframe-split-m32 = $(CFLAGS-gcc-O2-debugframe-split) $(M32)
CFLAGS-gcc-O2-debugframe-gz-m32    = $(CFLAGS-gcc-O2-debugframe-gz) $(M32)

cc = $(if $(filter musl-O2,$(1)),$(MUSL_CC),$(if $(filter clang-%,$(1)),clang,gcc))

# Move the debug sections (including .debug_frame) of $(1) to $(1).debug.
define split_debug
	$(if $(2),$(2),$(OBJCOPY)) --only-keep-debug $(1) $(1).debug
	$(if $(2),$(2),$(OBJCOPY)) --strip-debug --add-gnu-debuglink=$(1).debug $(1)
endef

# Embed an XZ-compressed MiniDebugInfo (.gnu_debugdata) ELF in a stripped binary.
define add_minidebuginfo
	$(OBJCOPY) --only-keep-debug $(1) $(1).tmp.debug
	$(OBJCOPY) --strip-debug $(1).tmp.debug $(1).tmp.mini
	$(XZ) -f $(1).tmp.mini
	$(STRIP) --strip-all $(1)
	$(OBJCOPY) --add-section .gnu_debugdata=$(1).tmp.mini.xz $(1)
	rm -f $(1).tmp.debug $(1).tmp.mini.xz
endef

$(BIN):
	mkdir -p $@

# Keep the relocation-bearing inputs out of the default recording set.
$(BIN)/libwork-gcc-O2-bolt.so: src/c/libwork.c src/c/work.h | $(BIN)
	mkdir -p build/bolt
	gcc -O2 -Wl,--emit-relocs -fPIC -shared -Wl,-soname,$(@F) -o build/bolt/$(@F) $<
	$(LLVM_BOLT) build/bolt/$(@F) -o $@

$(BIN)/c-gcc-O2-bolt: src/c/workload.c src/c/work.h src/c/bolt_order.txt $(BIN)/libwork-gcc-O2-bolt.so
	mkdir -p build/bolt
	gcc -O2 -fno-reorder-blocks-and-partition -Wl,--emit-relocs -pthread -o build/bolt/$(@F) $< \
		-L$(BIN) -l:libwork-gcc-O2-bolt.so -Wl,-rpath,'$$ORIGIN'
	$(LLVM_BOLT) build/bolt/$(@F) -o $@ --reorder-functions=user \
		--function-order=src/c/bolt_order.txt --split-functions --split-strategy=all

check-bolt: $(BIN)/c-gcc-O2-bolt
	python3 tools/check_bolt.py $(BIN)

$(BIN)/libwork-gcc-O2-align8-buildid.so: src/c/libwork.c src/c/work.h src/c/align8_buildid.S | $(BIN)
	gcc -O2 -g -DALIGN8_DSO -Wl,--build-id=none -fPIC -shared \
		-Wl,-soname,libwork-gcc-O2-align8-buildid.so -o $@ src/c/libwork.c src/c/align8_buildid.S

$(BIN)/c-gcc-O2-align8-buildid: src/c/workload.c src/c/work.h src/c/align8_buildid.S $(BIN)/libwork-gcc-O2-align8-buildid.so | $(BIN)
	gcc -O2 -g -Wl,--build-id=none -pthread -o $@ src/c/workload.c src/c/align8_buildid.S \
		-L$(BIN) -l:libwork-gcc-O2-align8-buildid.so -Wl,-rpath,'$$ORIGIN'

define split_c_rules
$$(BIN)/libwork-$(1).so $$(BIN)/libwork-$(1).so.debug &: src/c/libwork.c src/c/work.h | $$(BIN)
	$$(call cc,$(1)) $$(CFLAGS-$(1)) $$(LDFLAGS-$(1)) -fPIC -shared -Wl,-soname,libwork-$(1).so -o $$(BIN)/libwork-$(1).so $$<
	$$(call split_debug,$$(BIN)/libwork-$(1).so)

$$(BIN)/c-$(1) $$(BIN)/c-$(1).debug &: src/c/workload.c src/c/work.h $$(BIN)/libwork-$(1).so $$(BIN)/libwork-$(1).so.debug
	$$(call cc,$(1)) $$(CFLAGS-$(1)) $$(LDFLAGS-$(1)) -pthread -o $$(BIN)/c-$(1) $$< \
		-L$$(BIN) -l:libwork-$(1).so -Wl,-rpath,'$$$$ORIGIN'
	$$(call split_debug,$$(BIN)/c-$(1))
endef

$(foreach v,gcc-O2-debugframe-split gcc-O2-debugframe-split-m32,$(eval $(call split_c_rules,$(v))))

$(BIN)/libwork-%.so: src/c/libwork.c src/c/work.h | $(BIN)
	$(call cc,$*) $(CFLAGS-$*) $(LDFLAGS-$*) -fPIC -shared -Wl,-soname,libwork-$*.so -o $@ $<
	$(if $(COMPRESS-$*),$(COMPRESS-$*) $@)
	$(if $(POST-$*),$(POST-$*) $@)
	$(if $(MINIDEBUG-$*),$(call add_minidebuginfo,$@))

$(BIN)/c-gcc-O2-fp: CFLAGS-gcc-O2-fp += -DSPIN_FRAME_POINTER
$(BIN)/c-%: src/c/workload.c src/c/work.h $(BIN)/libwork-%.so
	$(call cc,$*) $(CFLAGS-$*) $(LDFLAGS-$*) -pthread -o $@ $< \
		-L$(BIN) -l:libwork-$*.so -Wl,-rpath,'$$ORIGIN'
	$(if $(COMPRESS-$*),$(COMPRESS-$*) $@)
	$(if $(POST-$*),$(POST-$*) $@)
	$(if $(MINIDEBUG-$*),$(call add_minidebuginfo,$@))

$(CFI_MIXED): src/c/workload.c src/c/work.h | $(BIN)
	gcc $(WORKLOAD_CFLAGS) -pthread -o $@ $< \
		-L$(BIN) -l:$(notdir $(filter %.so,$^)) -Wl,-rpath,'$$ORIGIN'

$(BIN)/c-gcc-O2-cfi-exe: WORKLOAD_CFLAGS := $(CFLAGS-gcc-O2-fp)
$(BIN)/c-gcc-O2-cfi-exe: $(BIN)/libwork-gcc-O2-fp-nocfi.so
$(BIN)/c-gcc-O2-cfi-dso: WORKLOAD_CFLAGS := $(CFLAGS-gcc-O2-fp-nocfi)
$(BIN)/c-gcc-O2-cfi-dso: $(BIN)/libwork-gcc-O2-fp.so

# Position-independent objects whose first PT_LOAD is at a non-zero address:
# the program in -base-exe (lld, as GNU ld makes a non-zero-based PIE ET_EXEC;
# c-gcc-O2-lld with the same library is its control), libwork in -base-dso
# (GNU ld; c-gcc-O2 is its control).
$(BIN)/libwork-gcc-O2-base.so: src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g -fPIC -shared -Wl,-Ttext-segment=0x20000000 -Wl,-soname,$(@F) -o $@ $<

$(BIN)/c-gcc-O2-base-exe: src/c/workload.c src/c/work.h $(BIN)/libwork-gcc-O2-lld.so
	gcc -O2 -g -pthread -fuse-ld=lld -Wl,--image-base=0x10000000 -o $@ $< \
		-L$(BIN) -l:libwork-gcc-O2-lld.so -Wl,-rpath,'$$ORIGIN'

$(BIN)/c-gcc-O2-base-dso: src/c/workload.c src/c/work.h $(BIN)/libwork-gcc-O2-base.so
	gcc -O2 -g -pthread -o $@ $< -L$(BIN) -l:libwork-gcc-O2-base.so -Wl,-rpath,'$$ORIGIN'

$(BIN)/c-gcc-O2-static: src/c/workload.c src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g -static -pthread -o $@ src/c/workload.c src/c/libwork.c

# Explicit opt-in only. Keep the original non-PIE image for comparison.
$(BIN)/c-gcc-O2-static-upx: $(BIN)/c-gcc-O2-static
	$(UPX) -q --force-overwrite -o $@ $<

.PHONY: check-upx
check-upx: $(BIN)/c-gcc-O2-static-upx
	$(UPX) -t $<
	$< 1

# mold emits .eh_frame_hdr by default for -static.
$(BIN)/c-gcc-O2-static-mold: src/c/workload.c src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g -static -pthread -fuse-ld=mold -o $@ src/c/workload.c src/c/libwork.c

$(STATIC_HDR): $(BIN)/c-gcc-O2-static-hdr-%: src/c/workload.c src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g -static -pthread -fuse-ld=$* -Wl,--eh-frame-hdr -o $@ $(filter %.c,$^)

$(BIN)/c-gcc-O2-static-pie: src/c/workload.c src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g -static-pie -pthread -o $@ $(filter %.c,$^)

$(SECTIONLESS): $(BIN)/c-gcc-O2-sectionless-%: src/c/workload.c src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g -pthread -fuse-ld=$* -Wl,-z,nosectionheader -o $@ $(filter %.c,$^)

$(BIN)/c-gcc-O2-sstrip-lld: src/c/workload.c src/c/libwork.c src/c/work.h tools/sstrip.py | $(BIN)
	gcc -O2 -g -pthread -fuse-ld=lld -o $@ $(filter %.c,$^)
	python3 tools/sstrip.py -z $@

$(BIN)/c-gcc-O2-sstrip-static: src/c/workload.c src/c/libwork.c src/c/work.h tools/sstrip.py | $(BIN)
	gcc -O2 -g -static -pthread -Wl,--eh-frame-hdr -o $@ $(filter %.c,$^)
	python3 tools/sstrip.py -z $@

# Keep the native and objcopy debuglink cases on the same mold-linked workload.
$(MOLD_SPLIT) $(MOLD_SPLIT).dbg &: src/c/workload.c src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g $(NOCFI) -pthread -fuse-ld=mold -Wl,--separate-debug-file,--no-detach \
		-o $(MOLD_SPLIT) $(filter %.c,$^)

$(MOLD_OBJCOPY) $(MOLD_OBJCOPY).debug &: src/c/workload.c src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g $(NOCFI) -pthread -fuse-ld=mold -o $(MOLD_OBJCOPY) $(filter %.c,$^)
	$(call split_debug,$(MOLD_OBJCOPY))

$(BIN)/alias-zero: ALIAS_FLAGS := -Wa,--defsym,ZERO_SIZE=1
$(FRAME_ALIASES): src/c/frame.s | $(BIN)
	gcc -nostdlib -no-pie -Wa,--defsym,SPIN_ALIAS=1 $(ALIAS_FLAGS) \
		-Wl,-Ttext=0x401000,--eh-frame-hdr -o $@ $<

build/frame:
	mkdir -p $@

build/frame/large.o: src/c/frame.s | build/frame
	$(LLVM_MC) -triple=x86_64-linux-gnu -filetype=obj --large-code-model -o $@ $<

$(BIN)/frame-lld-near: TEXT_BASE := 0x401000
$(BIN)/frame-lld-near: EH_HDR_PAD := 0
ID32_HEX := 000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f
$(BIN)/frame-lld-wide: TEXT_BASE := 0x401000
# src/c/frame.s has 3 FDEs; widening each (start, fde) pair from sdata4 to sdata8 adds 3 * 8 bytes.
$(BIN)/frame-lld-wide: EH_HDR_PAD := 24
$(BIN)/frame-lld-far: TEXT_BASE := 0x100401000
$(BIN)/frame-lld-near: build/frame/large.o src/c/frame.lds | $(BIN)
	$(LD_LLD) --build-id=sha1 --eh-frame-hdr --defsym=text_base=$(TEXT_BASE) --defsym=eh_hdr_pad=$(EH_HDR_PAD) -T src/c/frame.lds -o $@ $<
$(BIN)/frame-lld-id32: build/frame/large.o src/c/frame.lds | $(BIN)
	$(LD_LLD) --build-id=0x$(ID32_HEX) --eh-frame-hdr --defsym=text_base=0x401000 --defsym=eh_hdr_pad=0 -T src/c/frame.lds -o $@ $<
$(BIN)/frame-lld-wide: build/frame/large.o src/c/frame.lds tools/patch_eh_hdr.py | $(BIN)
	$(LD_LLD) --build-id --eh-frame-hdr --defsym=text_base=$(TEXT_BASE) --defsym=eh_hdr_pad=$(EH_HDR_PAD) -T src/c/frame.lds -o $@ $<
	python3 tools/patch_eh_hdr.py --mode wide $@

# Older lld can relocate the 64-bit FDEs but cannot index them. Reserve
# 16 bytes for the header and 3 * 16 for the (PC, FDE) pairs in that case.
$(BIN)/frame-lld-far: build/frame/large.o src/c/frame.lds tools/patch_eh_hdr.py | $(BIN)
	@set -e; \
	set -- $(LD_LLD) --build-id --defsym=text_base=$(TEXT_BASE) -T src/c/frame.lds -o $@ $<; \
	if log=$$("$$@" --eh-frame-hdr --defsym=eh_hdr_pad=0 2>&1); then \
		if test -n "$$log"; then echo "$$log" >&2; fi; \
	else \
		case "$$log" in \
			*"PC offset is too large"*) echo "Generating a 64-bit unwind index for $@" ;; \
			*) echo "$$log" >&2; exit 1 ;; \
		esac; \
		"$$@" --no-eh-frame-hdr --defsym=eh_hdr_pad=64; \
		python3 tools/patch_eh_hdr.py --mode far $@; \
	fi

build/frame/sframe-mixed.o: src/c/frame.s | build/frame
	$(AS) --gsframe -o $@ $<

build/frame/sframe-only.o: src/c/frame.s | build/frame
	$(AS) --gsframe --defsym SFRAME_ONLY=1 -o $@ $<

$(BIN)/frame-sframe-%: build/frame/sframe-%.o | $(BIN)
	$(LD) --eh-frame-hdr -o $@ $<

$(BIN)/cfi-edge: src/c/cfi_edge_main.c src/c/cfi_edge.s | $(BIN)
	gcc -O2 -g -o $@ $^

build/frame/cfi-edge-debugframe.o: src/c/cfi_edge.s | build/frame
	$(AS) --defsym DEBUG_FRAME_ONLY=1 -o $@ $<

$(BIN)/cfi-edge-debugframe: src/c/cfi_edge_main.c build/frame/cfi-edge-debugframe.o | $(BIN)
	gcc -O2 -g $(NOCFI) -o $@ $^

$(BIN)/cfi-expr-edge: src/cfi/expr_edge.c src/cfi/expr_edge.S | $(BIN)
	gcc -O2 -g -fPIE -pie -fomit-frame-pointer -fasynchronous-unwind-tables -Wl,--build-id=sha1 -o $@ $^

$(BIN)/cfi-expr-edge-split $(BIN)/cfi-expr-edge-split.debug &: src/cfi/expr_edge.c src/cfi/expr_edge.S | $(BIN)
	gcc -O2 -g -fPIE -pie -fomit-frame-pointer -fasynchronous-unwind-tables -Wl,--build-id=md5 -o $(BIN)/cfi-expr-edge-split $^
	$(call split_debug,$(BIN)/cfi-expr-edge-split)

$(BIN)/cfi-encoding-edge: src/cfi/encoding_edge.c src/cfi/encoding_edge.S | $(BIN)
	gcc -O2 -g -fPIE -pie -fomit-frame-pointer -fasynchronous-unwind-tables -o $@ $^

$(BIN)/cfi-pcrel-sleb: src/cfi/pcrel_sleb.c src/cfi/pcrel_sleb.S tools/patch_pcrel_sleb.py | $(BIN)
	gcc -O2 -g -fPIE -pie -fomit-frame-pointer -fasynchronous-unwind-tables -Wl,--build-id -o $@ src/cfi/pcrel_sleb.c src/cfi/pcrel_sleb.S
	python3 tools/patch_pcrel_sleb.py $@ pcrel_sleb_frame

$(BIN)/cfi-reg-expr: src/cfi/reg_expr.c src/cfi/reg_expr.S | $(BIN)
	gcc -O2 -g -fPIE -pie -fomit-frame-pointer -fasynchronous-unwind-tables -o $@ $^

$(BIN)/noreturn-end: src/cfi/noreturn_end.c | $(BIN)
	gcc -O2 -g -falign-functions=1 -fno-reorder-functions -fno-optimize-sibling-calls -o $@ $<

# Only the separately compiled bridge changes between the three binaries.
build/frame/bridge-control.o: BRIDGE_FLAGS := $(FP) -fasynchronous-unwind-tables
build/frame/bridge-fp.o: BRIDGE_FLAGS := $(FP) $(NOCFI)
build/frame/bridge-frameless.o: BRIDGE_FLAGS := -fomit-frame-pointer $(NOCFI)
build/frame/bridge-%.o: src/cfi/bridge.c | build/frame
	gcc -O2 -g0 $(BRIDGE_FLAGS) -c -o $@ $<

$(CFI_BRIDGES): $(BIN)/cfi-bridge-%: src/cfi/driver.c src/cfi/leaf.c build/frame/bridge-%.o | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -o $@ $^

build/frame/dbg-driver.o: src/cfi/driver.c | build/frame
	gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -c -o $@ $<

build/frame/dbg-leaf.o: src/cfi/leaf.c | build/frame
	gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -c -o $@ $<

build/frame/dbg-bridge-eh.o: src/cfi/bridge.c | build/frame
	gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -c -o $@ $<

build/frame/dbg-bridge-debug.o: src/cfi/bridge.c | build/frame
	gcc -O2 -g -fomit-frame-pointer $(NOCFI) -c -o $@ $<

$(BIN)/cfi-debug-bridge-eh: build/frame/dbg-driver.o build/frame/dbg-leaf.o build/frame/dbg-bridge-eh.o | $(BIN)
	gcc -Wl,--build-id=sha1 -o $@ $^

$(BIN)/cfi-debug-bridge-both: build/frame/dbg-driver.o build/frame/dbg-leaf.o build/frame/dbg-bridge-debug.o | $(BIN)
	gcc -Wl,--build-id=sha1 -o $@ $^

$(BIN)/cfi-debug-bridge-hole: $(BIN)/cfi-debug-bridge-both tools/retag_build_id.py | $(BIN)
	cp $< $@
	python3 tools/retag_build_id.py --xor 0x01 $@
	$(OBJCOPY) --remove-section .debug_frame $@

$(BIN)/cfi-debug-bridge-side $(BIN)/cfi-debug-bridge-side.debug &: $(BIN)/cfi-debug-bridge-both tools/retag_build_id.py | $(BIN)
	cp $< $(BIN)/cfi-debug-bridge-side
	python3 tools/retag_build_id.py --xor 0x02 $(BIN)/cfi-debug-bridge-side
	$(call split_debug,$(BIN)/cfi-debug-bridge-side)

$(BIN)/libsetloc.so: src/cfi/setloc_dso.S | $(BIN)
	gcc -O2 -g -fPIC -shared $(NOCFI) -o $@ $<

$(BIN)/cfi-setloc-debugframe: src/cfi/setloc_main.c $(BIN)/libsetloc.so | $(BIN)
	gcc -O2 -g $(NOCFI) -o $@ $< -L$(BIN) -lsetloc -Wl,-rpath,'$$ORIGIN'

$(BIN)/cfi-sized-aug: src/cfi/sized_aug_main.c src/cfi/sized_aug.S | $(BIN)
	gcc -O2 -g -fuse-ld=lld -o $@ $^

$(BIN)/fallback-edge: src/c/fallback_edge.c src/c/fallback_asm.S | $(BIN)
	gcc -O2 -g -no-pie -fno-optimize-sibling-calls -o $@ $^

$(BIN)/exec-replace-before: src/c/exec_replace.c | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -pthread -DEXEC_ROLE=0 -o $@ $<

$(BIN)/exec-replace-after: src/c/exec_replace.c | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -DEXEC_ROLE=1 -o $@ $<

$(BIN)/exec-replace-nohdr-before: src/c/exec_replace.c | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -pthread -Wl,--no-eh-frame-hdr -DEXEC_ROLE=0 -o $@ $<

$(BIN)/exec-replace-nohdr-after: src/c/exec_replace.c | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -Wl,--no-eh-frame-hdr -DEXEC_ROLE=1 -o $@ $<

$(BIN)/second-rx-segment: experiments/mappings/phase.c experiments/mappings/spin.S | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -no-pie -Wl,--build-id=sha1 \
		-DPHASE=2 -Wl,--section-start=.phase_leaf=0x500000 -o $@ $^ -pthread

$(BIN)/second-rx-control: experiments/mappings/phase.c experiments/mappings/spin.S experiments/mappings/contiguous.ld | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -no-pie -Wl,--build-id=sha1 \
		-DPHASE=2 -Wl,-T,experiments/mappings/contiguous.ld -o $@ experiments/mappings/phase.c experiments/mappings/spin.S -pthread

$(BIN)/libnoncontig.so: src/c/noncontig_dso.c | $(BIN)
	gcc -O2 -g -fPIC -shared -fuse-ld=bfd -Wl,-soname,libnoncontig.so \
		-Wl,--section-start=.far_text=0x200000 -o $@ $<

$(BIN)/noncontig-dso: src/c/noncontig_main.c $(BIN)/libnoncontig.so | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -o $@ $< \
		-L$(BIN) -l:libnoncontig.so -Wl,-rpath,'$$ORIGIN'

$(BIN)/libreuse-a.so: src/c/dso_reuse_a.c | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -fPIC -shared -o $@ $<

$(BIN)/libreuse-b.so: src/c/dso_reuse_b.c | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -fPIC -shared -o $@ $<

$(BIN)/dso-reuse: src/c/dso_reuse.c $(BIN)/libreuse-a.so $(BIN)/libreuse-b.so | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -o $@ $< -ldl

$(BIN)/sig-nested: src/c/sig_nested.c | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -o $@ $<

build/cache-stress/stress.c: tools/gen_cache_stress.py
	python3 tools/gen_cache_stress.py --count 300 -o $@

$(BIN)/cache-stress: build/cache-stress/stress.c | $(BIN)
	gcc -O2 -g -fno-optimize-sibling-calls -o $@ $<

$(BIN)/edge-m32: src/x86/edge_main.c src/x86/edge.S | $(BIN)
	gcc -O2 -g $(M32) -o $@ $^

$(BIN)/datarel-m32: src/x86/datarel_main.c src/x86/datarel.S | $(BIN)
	gcc -O2 -g $(M32) -o $@ $^

$(BIN)/cfi-realign-control: REALIGN_FLAGS := -DFIXED_SAVES
$(REALIGN_CASES): src/cfi/driver.c src/cfi/realign.S | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables $(REALIGN_FLAGS) -o $@ $^

$(BIN)/fp-chain-control: CHAIN_FLAGS := -DWITH_CFI
$(FP_CHAINS): src/cfi/driver.c src/cfi/leaf.c src/cfi/fp_chain.S | $(BIN)
	gcc -O2 -g $(FP) -fasynchronous-unwind-tables $(CHAIN_FLAGS) -o $@ $^

$(BIN)/fp-stride-limit: STRIDE_FLAGS := -DSTRIDE=16384
$(BIN)/fp-stride-over: STRIDE_FLAGS := -DSTRIDE=16400
$(BIN)/fp-stride-control: STRIDE_FLAGS := -DSTRIDE=16400 -DWITH_CFI
$(FP_STRIDES): src/cfi/driver.c src/cfi/leaf.c src/cfi/stride.S | $(BIN)
	gcc -O2 -g $(FP) -fasynchronous-unwind-tables $(STRIDE_FLAGS) -o $@ $^

$(BIN)/fp-altstack: src/cfi/fp_altstack.c src/cfi/switch_call.S | $(BIN)
	gcc -O2 -g0 $(FP) $(NOCFI) -fno-optimize-sibling-calls -o $@ $^

$(BIN)/fp-altstack-control: src/cfi/fp_altstack.c src/cfi/switch_call.S | $(BIN)
	gcc -O2 -g $(FP) -fasynchronous-unwind-tables -fno-optimize-sibling-calls -DWITH_CFI -o $@ $^

$(BIN)/cfi-register-swap: REGISTER_MODE := 1
$(BIN)/cfi-register-stack: REGISTER_MODE := 2
$(BIN)/cfi-register-swap $(BIN)/cfi-register-stack: experiments/register-rules/main.c \
		experiments/register-rules/work.S src/cfi/leaf.c | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -DMODE=$(REGISTER_MODE) -o $@ $^

$(BIN)/libns-hop.so: experiments/mappings/ns-hop.c experiments/mappings/ns-hop.h | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fPIC -shared -o $@ $<

$(BIN)/namespace-hops: experiments/mappings/namespaces.c experiments/mappings/ns-hop.h $(BIN)/libns-hop.so
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -o $@ $< -ldl

$(BIN)/ffi-callback: experiments/runtime/ffi_matrix.c | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fno-optimize-sibling-calls -o $@ $< -lffi

# Keep text VA equal to file offset to isolate FDE lookup from load-bias handling.
$(BIN)/fde-nested: FDE_FLAGS := -Wa,--defsym,NESTED=1
$(BIN)/fde-nested-control: FDE_FLAGS := -Wa,--defsym,NESTED=0
$(BIN)/fde-nested-nohdr-inner: FDE_FLAGS := -Wa,--defsym,NESTED=1 -Wl,--no-eh-frame-hdr
$(BIN)/fde-nested-nohdr-outer: FDE_FLAGS := -Wa,--defsym,NESTED=1,--defsym,OUTER_FIRST=1 -Wl,--no-eh-frame-hdr
$(filter-out $(BIN)/fde-zero-range,$(FDE_CASES)): src/cfi/driver.c src/cfi/overlap.s | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -fuse-ld=lld \
		-Wl,--no-rosegment $(FDE_FLAGS) -o $@ $^

$(BIN)/fde-zero-range: src/cfi/driver.c src/cfi/leaf.c src/cfi/zero_range.S | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -fuse-ld=lld \
		-Wl,--no-rosegment,--no-eh-frame-hdr -o $@ $^

$(BIN)/eh-split-phdr-control: src/cfi/driver.c src/cfi/leaf.c src/cfi/bridge.c | $(BIN)
	gcc -O2 -g -no-pie -fomit-frame-pointer -fasynchronous-unwind-tables -fuse-ld=bfd \
		-Wl,--build-id=sha1,--section-start=.eh_frame=0x500000 -o $@ $^

$(BIN)/eh-split-phdr-sstrip build/frame/eh-split-phdr-sstrip.syms.json &: $(BIN)/eh-split-phdr-control tools/retag_build_id.py tools/sstrip.py | $(BIN) build/frame
	cp $< $(BIN)/eh-split-phdr-sstrip
	python3 tools/retag_build_id.py --xor 0x53 $(BIN)/eh-split-phdr-sstrip
	python3 tools/sstrip.py -z --write-symmap build/frame/eh-split-phdr-sstrip.syms.json \
		--symbols leaf,bridge,outer,main,_start $(BIN)/eh-split-phdr-sstrip

$(BIN)/eh-omit-table: src/cfi/driver.c src/cfi/leaf.c src/cfi/bridge.c tools/patch_eh_hdr.py | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -fasynchronous-unwind-tables -Wl,--build-id -o $@ $(filter %.c,$^)
	python3 tools/patch_eh_hdr.py $@

# A non-PIE mixed_cfi program with its .eh_frame_hdr table left intact or
# patched so that bridge (the last FDE) and leaf are swapped, bridge is not
# counted, or fde_count claims entries past the end of the section. Three
# more copies set an unknown header version, or re-encode the table entries
# as pcrel or eh_frame_ptr as datarel. The patcher gives each copy its own
# build ID, so the control must have one.
$(BIN)/eh-hdr-control: src/cfi/driver.c src/cfi/leaf.c src/cfi/bridge.c | $(BIN)
	gcc -O2 -g -no-pie -fomit-frame-pointer -fasynchronous-unwind-tables -Wl,--build-id -o $@ $^

$(EH_HDR_PATCHED): $(BIN)/eh-hdr-%: $(BIN)/eh-hdr-control tools/patch_eh_hdr.py | $(BIN)
	cp $< $@
	python3 tools/patch_eh_hdr.py --mode $* $@

build/frame/tombstone-driver.o: src/cfi/driver.c | build/frame
	gcc -O2 -g -mcmodel=large -fno-pie -fomit-frame-pointer -fasynchronous-unwind-tables -c -o $@ $<

build/frame/tombstone-leaf.o: src/cfi/leaf.c | build/frame
	gcc -O2 -g -fno-pie -fomit-frame-pointer -fasynchronous-unwind-tables -c -o $@ $<

build/frame/tombstone-bridge.o: src/cfi/bridge.c | build/frame
	gcc -O2 -g0 -mcmodel=large -fno-pie $(FP) $(NOCFI) -c -o $@ $<
	$(OBJCOPY) --rename-section .text=.far_text $@

build/frame/tombstone-pad.o: src/cfi/tombstone_pad.S | build/frame
	gcc -c -o $@ $<

$(BIN)/eh-tombstone-control: build/frame/tombstone-driver.o build/frame/tombstone-leaf.o \
		build/frame/tombstone-bridge.o build/frame/tombstone-pad.o | $(BIN)
	gcc -no-pie -Wl,--build-id,--section-start=.far_text=0x80500000 -o $@ $^

$(BIN)/eh-tombstone-far: $(BIN)/eh-tombstone-control tools/patch_eh_hdr.py | $(BIN)
	cp $< $@
	python3 tools/patch_eh_hdr.py --mode tombstone $@

$(BIN)/cfi-dwarf64: src/cfi/driver.c src/cfi/leaf.c src/cfi/dwarf64.S | $(BIN)
	gcc -O2 -g -no-pie -fomit-frame-pointer -fasynchronous-unwind-tables -o $@ $^

# _Unwind_Backtrace and _Unwind_RaiseException come from libgcc_s.so.1.
$(BIN)/libgcc-unwind: src/unwinder/workload.c src/unwinder/personality.S | $(BIN)
	gcc -O2 -g -shared-libgcc -o $@ $^

$(BIN)/libifunc-impl.so: src/ifunc/impl.c | $(BIN)
	gcc -O2 -g -fPIC -shared -Wl,-soname,libifunc-impl.so -o $@ $<

$(BIN)/libifunc-user.so: src/ifunc/user.c $(BIN)/libifunc-impl.so
	gcc -O2 -g -fPIC -shared -Wl,-z,lazy -Wl,-soname,libifunc-user.so -o $@ $< \
		-L$(BIN) -l:libifunc-impl.so

$(BIN)/apx-edge: src/x86/apx_main.c src/x86/apx.S | $(BIN)
	gcc -O2 -g -fomit-frame-pointer -o $@ $^

$(BIN)/shstk-edge: src/x86/shstk_main.c src/x86/shstk.S | $(BIN)
	gcc -O2 -g -fcf-protection=full -fomit-frame-pointer -Wl,-z,cet-report=error -o $@ $^

build/uprobe/target.o: src/uprobe/target.c | $(BIN)
	mkdir -p build/uprobe
	gcc -O2 -g -fPIE -fcf-protection=none -Wno-unused-parameter -c -o $@ $<

$(BIN)/uprobe-workload: UPROBE_LINKER := bfd
$(BIN)/uprobe-workload-lld: UPROBE_LINKER := lld
$(BIN)/uprobe-workload-mold: UPROBE_LINKER := mold
$(UPROBE_CASES) $(BIN)/uprobe-workload-mold: src/uprobe/workload.c build/uprobe/target.o | $(BIN)
	gcc -O2 -g -fPIE -pie -fno-optimize-sibling-calls -fuse-ld=$(UPROBE_LINKER) -o $@ $^

build/compact/main_v5.o: src/compact/main.c src/compact/inline_chain.h | $(BIN)
	mkdir -p build/compact
	gcc -O2 -g -gdwarf-5 -fno-pie -ffunction-sections -fno-optimize-sibling-calls -c -o $@ $<

build/compact/unit_v4.o: src/compact/unit_v4.c src/compact/inline_chain.h | $(BIN)
	mkdir -p build/compact
	gcc -O2 -g -gdwarf-4 -fno-pie -ffunction-sections -fno-optimize-sibling-calls -c -o $@ $<

$(BIN)/compact-mold-control: build/compact/main_v5.o build/compact/unit_v4.o | $(BIN)
	gcc -fno-pie -no-pie -fuse-ld=mold -Wl,--gc-sections,--build-id=sha1 -o $@ $^

$(BIN)/compact-mold-compact: build/compact/main_v5.o build/compact/unit_v4.o | $(BIN)
	gcc -fno-pie -no-pie -fuse-ld=mold -Wl,--gc-sections,--build-id=md5,--compact-debug -o $@ $^

$(BIN)/compact-mold-split $(BIN)/compact-mold-split.dbg &: build/compact/main_v5.o build/compact/unit_v4.o | $(BIN)
	gcc -fno-pie -no-pie -fuse-ld=mold -Wl,--gc-sections,--build-id=sha256,--separate-debug-file,--no-detach -o $(BIN)/compact-mold-split $^

$(BIN)/compact-mold-compact-split $(BIN)/compact-mold-compact-split.dbg &: build/compact/main_v5.o build/compact/unit_v4.o | $(BIN)
	gcc -fno-pie -no-pie -fuse-ld=mold -Wl,--gc-sections,--build-id=sha1,--compact-debug,--separate-debug-file,--no-detach -o $(BIN)/compact-mold-compact-split $^

$(BIN)/c-gcc-O2-xonly-mold: src/c/workload.c src/c/work.h $(BIN)/libwork-gcc-O2-mold.so | $(BIN)
	gcc -O2 -g -pthread -fuse-ld=mold -Wl,--execute-only,--build-id=fast -o $@ $< \
		-L$(BIN) -l:libwork-gcc-O2-mold.so -Wl,-rpath,'$$ORIGIN'

$(BIN)/eh-mold-empty-fde: src/cfi/driver.c src/cfi/leaf.c src/cfi/bridge.c src/cfi/empty_cold.S | $(BIN)
	gcc -O2 -g -no-pie -fomit-frame-pointer -fasynchronous-unwind-tables -fuse-ld=mold -Wl,--build-id=fast -o $@ $^

check-mold: $(BIN)/uprobe-workload $(MOLD_CASES)
	python3 tools/check_mold.py $(BIN)

$(BIN)/ifunc-lazy: src/ifunc/workload.c $(BIN)/libifunc-impl.so $(BIN)/libifunc-user.so
	gcc -O2 -g -o $@ $< -L$(BIN) -l:libifunc-impl.so -Wl,-rpath,'$$ORIGIN'

$(BIN)/cfi-cycle: src/c/cfi_cycle_main.c src/c/cfi_cycle.s | $(BIN)
	gcc -O2 -g -o $@ $^

$(BIN)/plugins/%/libplugin.so: $(BIN)/libplugin-%.so
	mkdir -p $(@D)
	cp $< $@

$(BIN)/dynamic-corner: src/c/dynamic_corner.c src/c/work.h $(BIN)/libplugin-a.so $(BIN)/libplugin-b.so \
	$(addprefix $(BIN)/plugins/,a/libplugin.so b/libplugin.so) | $(BIN)
	gcc -O2 -g -pthread -o $@ $< -ldl -Wl,-rpath,'$$ORIGIN'

$(BIN)/libplugin-lifecycle.so: src/c/plugin_lifecycle_dso.c | $(BIN)
	gcc -O2 -g -fPIC -shared -o $@ $<

$(BIN)/plugin-lifecycle: src/c/plugin_lifecycle.c $(BIN)/libplugin-lifecycle.so | $(BIN)
	gcc -O2 -g -o $@ $< -ldl -Wl,-rpath,'$$ORIGIN'

$(BIN)/splitstack-gcc: SPLIT_STACK := -fsplit-stack
$(BIN)/splitstack-gcc $(BIN)/splitstack-gcc-control: src/c/splitstack.c | $(BIN)
	gcc -O2 -g -fuse-ld=bfd $(SPLIT_STACK) -o $@ $<

$(BIN)/icf-clang-control: ICF_FLAGS := -fuse-ld=lld
$(filter-out $(BIN)/icf-clang-control,$(ICF)): ICF_FLAGS = -fuse-ld=$* -Wl,--icf=all
$(ICF): $(BIN)/icf-clang-%: src/c/icf.c | $(BIN)
	clang -O2 -g -ffunction-sections $(ICF_FLAGS) -o $@ $<

$(BIN)/libplugin-%.so: src/c/plugin.c src/c/work.h | $(BIN)
	gcc -O2 -g -fPIC -shared -Wl,--build-id -DPLUGIN_$(shell echo $* | tr a-z A-Z) -o $@ $<

# Use a private search path so native and i386 plugins can coexist.
$(BIN)/m32/libplugin-%.so: src/c/plugin.c src/c/work.h
	mkdir -p $(@D)
	gcc $(M32) -O2 -g -fPIC -shared -Wl,--build-id -DPLUGIN_$(shell echo $* | tr a-z A-Z) -o $@ $<

$(M32_CORNER): $(BIN)/corner-%: src/c/corner.c src/c/work.h $(BIN)/m32/libplugin-a.so $(BIN)/m32/libplugin-b.so
	$(call cc,$*) $(CFLAGS-$*) -pthread -o $@ $< -ldl -Wl,-rpath,'$$ORIGIN/m32'

$(BIN)/corner-%: src/c/corner.c src/c/work.h $(BIN)/libplugin-a.so $(BIN)/libplugin-b.so
	$(call cc,$*) $(CFLAGS-$*) $(LDFLAGS-$*) -pthread -o $@ $< -ldl -Wl,-rpath,'$$ORIGIN'

cpp_compiler = $(if $(filter clang-%,$(1)),clang++,g++)
# Check the coroutine scenario with the compiler used for this variant.
cpp_standard = $(shell if $(1) -std=c++20 -DHAVE_CPP_COROUTINES -pthread \
		-fsyntax-only src/cpp/workload.cpp >/dev/null 2>&1; then \
		echo '-std=c++20 -DHAVE_CPP_COROUTINES'; else echo '-std=c++11'; fi)

$(BIN)/cpp-%: src/cpp/workload.cpp | $(BIN)
	$(call cpp_compiler,$*) $(call cpp_standard,$(call cpp_compiler,$*)) \
		-$(lastword $(subst -, ,$*)) -g -pthread -o $@ $<

$(BIN)/inlines-cpp: src/cpp/inlines.cpp | $(BIN)
	g++ -O2 -g -o $@ $<

build/dwp-mixed/loose/gcc_unit.o build/dwp-mixed/loose/gcc_unit.dwo &: src/dwp/gcc_unit.c | $(BIN)
	mkdir -p build/dwp-mixed/loose
	gcc -O2 -gdwarf-4 -gsplit-dwarf -c $< -o build/dwp-mixed/loose/gcc_unit.o

build/dwp-mixed/loose/clang_unit.o build/dwp-mixed/loose/clang_unit.dwo &: src/dwp/clang_unit.c src/dwp/clang_inline.h | $(BIN)
	mkdir -p build/dwp-mixed/loose
	clang -O2 -gdwarf-4 -gsplit-dwarf -c $< -o build/dwp-mixed/loose/clang_unit.o

$(BIN)/dwp-mixed-loose: build/dwp-mixed/loose/gcc_unit.o build/dwp-mixed/loose/gcc_unit.dwo build/dwp-mixed/loose/clang_unit.o build/dwp-mixed/loose/clang_unit.dwo | $(BIN)
	gcc -Wl,--build-id=sha1 -o $@ build/dwp-mixed/loose/gcc_unit.o build/dwp-mixed/loose/clang_unit.o

$(BIN)/dwp-mixed $(BIN)/dwp-mixed.dwp &: src/dwp/gcc_unit.c src/dwp/clang_unit.c src/dwp/clang_inline.h | $(BIN)
	rm -rf build/dwp-mixed/pkg && mkdir -p build/dwp-mixed/pkg
	gcc -O2 -gdwarf-4 -gsplit-dwarf -c src/dwp/gcc_unit.c -o build/dwp-mixed/pkg/gcc_unit.o
	clang -O2 -gdwarf-4 -gsplit-dwarf -c src/dwp/clang_unit.c -o build/dwp-mixed/pkg/clang_unit.o
	gcc -Wl,--build-id=md5 -o $(BIN)/dwp-mixed build/dwp-mixed/pkg/gcc_unit.o build/dwp-mixed/pkg/clang_unit.o
	$(LLVM_DWP) -e $(BIN)/dwp-mixed -o $(BIN)/dwp-mixed.dwp
	rm -f build/dwp-mixed/pkg/*.dwo

$(BIN)/dwfl-sources: tools/dwfl_sources.c | $(BIN)
	gcc -O2 -g -Wall -Wextra -o $@ $< -ldw -lelf

check-dwfl-sources: $(BIN)/dwfl-sources $(BIN)/cfi-bridge-fp $(BIN)/cfi-debug-bridge-both $(BIN)/c-gcc-O2
	$(BIN)/dwfl-sources --delay-ms 30 -- $(BIN)/cfi-bridge-fp 50 | grep -q 'outer.*\[ebl\]'
	$(BIN)/dwfl-sources --delay-ms 30 -- $(BIN)/cfi-debug-bridge-both 50 | grep -q 'outer.*\[dwarf\]'
	$(BIN)/dwfl-sources --delay-ms 30 -- $(BIN)/c-gcc-O2 50 c_pthread | grep -q 'thread_fn.*\[eh_frame\]'

$(BIN)/dwflst-sample: tools/dwflst_sample.c | $(BIN)
	gcc -O2 -g -Wall -Wextra -o $@ $< -ldw -lelf

check-dwflst-sample: $(BIN)/dwflst-sample $(BIN)/cfi-bridge-fp $(BIN)/cfi-expr-edge
	$(BIN)/dwflst-sample --delay-ms 30 -- $(BIN)/cfi-bridge-fp 50 | grep -q 'outer.*\[ebl\]'
	$(BIN)/dwflst-sample --delay-ms 30 -- $(BIN)/cfi-expr-edge 50 expr_addr | grep -q 'main.*\[dwarf\]'

check-dwflst-boundary: $(BIN)/dwflst-sample $(BIN)/cfi-bridge-control
	$(BIN)/dwflst-sample --delay-ms 30 --boundary-check --strict -- $(BIN)/cfi-bridge-control 50 | grep -q '^boundary-check: PASS'

RUST_SRC := src/rust/src/main.rs src/rust/Cargo.toml
CARGO := cargo build --quiet --manifest-path src/rust/Cargo.toml

$(BIN)/rust-debug: $(RUST_SRC) | $(BIN)
	+$(CARGO) --target-dir build/rust
	cp build/rust/debug/workload $@

$(BIN)/rust-release $(BIN)/rust-opt1 $(BIN)/rust-opts $(BIN)/rust-lto: $(BIN)/rust-%: $(RUST_SRC) | $(BIN)
	+$(CARGO) --profile $* --target-dir build/rust
	cp build/rust/$*/workload $@

$(BIN)/rust-release-fp: $(RUST_SRC) | $(BIN)
	+RUSTFLAGS="-C force-frame-pointers=yes" $(CARGO) --release --target-dir build/rust-fp
	cp build/rust-fp/release/workload $@

# Go 1.18 introduced -buildvcs. Check the selected Go command for the flag.
go_buildvcs = $(shell $(GO) help build 2>/dev/null | sed -n 's/^[[:space:]]*-buildvcs$$/-buildvcs=false/p')

$(BIN)/go: src/go/main.go src/go/go.mod | $(BIN)
	cd src/go && $(GO) build $(go_buildvcs) -o ../../$@ .

$(BIN)/go-noopt: src/go/main.go src/go/go.mod | $(BIN)
	cd src/go && $(GO) build $(go_buildvcs) -gcflags=all='-N -l' -o ../../$@ .

$(BIN)/go-gccgo: src/go/main.go | $(BIN)
	$(GCCGO) -O2 -g -fsplit-stack -static-libgo -fuse-ld=$(GCCGO_LINKER) -o $@ $<

$(BIN)/go-preempt: src/gopreempt/main.go src/gopreempt/go.mod | $(BIN)
	cd src/gopreempt && $(GO) build $(go_buildvcs) -o ../../$@ .

$(BIN)/gocgo: src/gocgo/main.go src/gocgo/go.mod | $(BIN)
	cd src/gocgo && CGO_ENABLED=1 CGO_CFLAGS='-O2 -g' $(GO) build $(go_buildvcs) -o ../../$@ .

$(BIN)/pthread-cancel: src/cancel/workload.cpp | $(BIN)
	g++ -std=c++11 -O2 -g -pthread -o $@ $<

$(BIN)/libaudit-target.so: src/audit/target.c | $(BIN)
	gcc -O2 -g -fPIC -shared -o $@ $<

$(BIN)/libaudit-plt.so: src/audit/audit.c | $(BIN)
	gcc -O2 -g -fPIC -shared -o $@ $<

$(BIN)/audit-plt: src/audit/workload.c $(BIN)/libaudit-target.so $(BIN)/libaudit-plt.so | $(BIN)
	gcc -O2 -g -fplt -Wl,-z,lazy -o $@ $< -L$(BIN) -laudit-target -Wl,-rpath,'$$ORIGIN'

.PHONY: scale
scale: $(addprefix $(BIN)/,scale-functions scale-threads scale-dlopen)

$(BIN)/scale-functions: src/scale/functions.c src/scale/functions.S src/scale/rounds.h | $(BIN)
	gcc -O2 -g -DFUNCTIONS=100000 -o $@ $(filter %.c %.S,$^)

$(BIN)/scale-threads: src/scale/threads.c src/scale/rounds.h | $(BIN)
	gcc -O2 -g -pthread -o $@ $<

$(BIN)/scale-dlopen: src/scale/dlopen.c src/scale/rounds.h src/c/work.h $(BIN)/libplugin-a.so $(BIN)/libplugin-b.so
	gcc -O2 -g -Isrc/c -o $@ $< -ldl -Wl,-rpath,'$$ORIGIN'

$(BIN)/jitmove: src/jitmove/workload.c src/jitmove/stub.S | $(BIN)
	gcc -O2 -g -fasynchronous-unwind-tables -o $@ $^

same-address: $(SAME_ADDRESS)

$(BIN)/same-address-a $(BIN)/same-address-debugframe-a: PAD_WORDS := 2
$(BIN)/same-address-b $(BIN)/same-address-debugframe-b: PAD_WORDS := 8
$(BIN)/same-address-a $(BIN)/same-address-b: $(BIN)/same-address-%: src/c/same_address.c | $(BIN)
	gcc -O2 -g -fno-pie -no-pie -fomit-frame-pointer -mno-red-zone -fno-stack-protector -Wl,--build-id \
		-DPAD_WORDS=$(PAD_WORDS) -DSPIN=spin_$* -DCALLER=caller_$* -o $@ $<
$(BIN)/same-address-debugframe-a $(BIN)/same-address-debugframe-b: $(BIN)/same-address-debugframe-%: src/c/same_address.c | $(BIN)
	gcc -O2 -g $(NOCFI) -fno-pie -no-pie -fomit-frame-pointer -mno-red-zone -fno-stack-protector -Wl,--build-id \
		-DPAD_WORDS=$(PAD_WORDS) -DSPIN=spin_$* -DCALLER=caller_$* -o $@ $<

$(BIN)/exec-self: src/c/exec_self.c | $(BIN)
	gcc -O2 -g -fPIE -pie -fomit-frame-pointer -fasynchronous-unwind-tables -fno-optimize-sibling-calls -o $@ $<

$(BIN)/clone-after: src/cfi/clone_after.c src/cfi/clone_after.S | $(BIN)
	gcc -O2 -g -fno-pie -no-pie -fomit-frame-pointer -fasynchronous-unwind-tables -Wl,--build-id -o $@ $^

$(BIN)/libnofile.so: src/nofile/lib.c | $(BIN)
	gcc -O2 -g -fPIC -shared -o $@ $<

$(BIN)/libnofile-cb.so: src/nofile/callback.c | $(BIN)
	gcc -O2 -g -fPIC -shared -o $@ $<

$(BIN)/nofile: src/nofile/workload.c $(BIN)/libnofile.so $(BIN)/libnofile-cb.so | $(BIN)
	gcc -O2 -g -o $@ $< -L$(BIN) -lnofile -Wl,-rpath,'$$ORIGIN'

$(BIN)/skid: src/c/skid.c | $(BIN)
	gcc -O2 -g -o $@ $<

$(BIN)/fault-entry: src/fault/workload.c src/fault/targets.s | $(BIN)
	gcc -O2 -g -o $@ $^

$(BIN)/outermost: src/outer/outer.c src/outer/outer.S | $(BIN)
	gcc -O2 -g -fno-optimize-sibling-calls -o $@ $^

$(BIN)/rseq-abort: src/rseq/rseq.c src/rseq/rseq.S | $(BIN)
	gcc -O2 -g -fno-optimize-sibling-calls -o $@ $^

$(BIN)/libtlsdesc.so: src/tls/libtls.c | $(BIN)
	gcc -O2 -g -fPIC -shared -mtls-dialect=gnu2 -o $@ $<

$(BIN)/tlsdesc: src/tls/tlsdesc.c $(BIN)/libtlsdesc.so | $(BIN)
	gcc -O2 -g -mtls-dialect=gnu2 -fno-optimize-sibling-calls -o $@ $< \
		-L$(BIN) -l:libtlsdesc.so -Wl,-rpath,'$$ORIGIN'

check-host-edges: $(BIN)/outermost $(BIN)/rseq-abort $(BIN)/tlsdesc
	readelf -wf $(BIN)/outermost | grep -q 'DW_CFA_undefined: r16'
	readelf -r $(BIN)/libtlsdesc.so | grep -q TLSDESC
	$(BIN)/outermost 1 outermost
	$(BIN)/rseq-abort 1 rseq_abort
	$(BIN)/tlsdesc 1 tlsdesc

$(BIN)/haskell: src/haskell/Workload.hs | $(BIN)
	mkdir -p build/haskell
	$(GHC) -O2 -g -outputdir build/haskell -o $@ $<

$(BIN)/swift-async: src/swift/Workload.swift | $(BIN)
	$(SWIFTC) -O -g -parse-as-library -o $@ $<

# All six workloads compute the same 32-bit checksum for three rounds.
.PHONY: check-runtimes
check-runtimes: $(BIN)/haskell $(BIN)/swift-async
	result=$$($(BIN)/haskell 3) && test "$$result" = 4173017363
	result=$$($(BIN)/swift-async 3) && test "$$result" = 4173017363
	tools/run-jit.sh --check wasmtime
	tools/run-jit.sh --check dotnet
	tools/run-jit.sh --check julia
	tools/run-jit.sh --check erlang

$(BIN)/ocaml: src/ocaml/workload.ml src/ocaml/callback.c | $(BIN)
	mkdir -p build/ocaml
	$(OCAMLOPT) -g -c -o build/ocaml/workload.cmx src/ocaml/workload.ml
	$(OCAMLOPT) -g -ccopt -O2 -ccopt "-o build/ocaml/callback.o" -c src/ocaml/callback.c
	$(OCAMLOPT) -g -o $@ build/ocaml/workload.cmx build/ocaml/callback.o

$(BIN)/libpac-unsigned.so $(BIN)/pac-aarch64-control $(BIN)/pac-aarch64-dso: PAC_FLAGS := -mbranch-protection=none
$(BIN)/libpac-signed.so $(BIN)/pac-aarch64-exe: PAC_FLAGS := -mbranch-protection=pac-ret+leaf
$(BIN)/pac-aarch64-exe $(BIN)/pac-aarch64-dso: PAC_CHECK := -DPAC_REQUIRED

$(PAC_LIBS): src/c/libwork.c src/c/work.h | $(BIN)
	$(AARCH64_CC) -O2 -g $(PAC_FLAGS) -fPIC -shared -Wl,-soname,$(@F) -o $@ $<

$(PAC_PROGRAMS): src/aarch64/pac.c src/c/work.h | $(BIN)
	$(AARCH64_CC) -O2 -g $(PAC_FLAGS) $(PAC_CHECK) -o $@ $< \
		-L$(BIN) -l:$(notdir $(filter %.so,$^)) -Wl,-rpath,'$$ORIGIN'

$(BIN)/pac-aarch64-control $(BIN)/pac-aarch64-exe: $(BIN)/libpac-unsigned.so
$(BIN)/pac-aarch64-dso: $(BIN)/libpac-signed.so

# Parameterized cross-compiled C + shared-library workloads and arch edge fixtures.
CROSS_VARIANTS-common := O2 O2-fp O2-debugframe O2-debugframe-split O2-no-eh-frame-hdr
CROSS_VARIANTS-riscv64 := $(CROSS_VARIANTS-common) O2-nocfi
CROSS_VARIANTS-armhf := $(CROSS_VARIANTS-common) O2-exidx O2-fp-arm

CROSS_CFLAGS-O2                  := -O2 -g
CROSS_CFLAGS-O2-fp               := -O2 -g -fno-omit-frame-pointer
CROSS_CFLAGS-O2-debugframe       := -O2 -g $(NOCFI)
CROSS_CFLAGS-O2-debugframe-split := -O2 -g $(NOCFI)
CROSS_CFLAGS-O2-no-eh-frame-hdr  := -O2 -g
CROSS_LDFLAGS-O2-no-eh-frame-hdr := -Wl,--no-eh-frame-hdr
CROSS_CFLAGS-O2-nocfi            := -O2 -g0 -fno-omit-frame-pointer $(NOCFI)
# armhf: unwind tables only in .ARM.exidx, as in distribution binaries
# without debug info, and frame pointers in ARM mode (r11) instead of the
# Thumb-2 default (r7).
CROSS_CFLAGS-O2-exidx            := -O2 -g0 -funwind-tables
CROSS_CFLAGS-O2-fp-arm           := -O2 -g -marm -fno-omit-frame-pointer

CROSS_CC-aarch64     = $(CROSS_AARCH64_CC)
CROSS_CC-riscv64     = $(CROSS_RISCV64_CC)
CROSS_CC-armhf       = $(CROSS_ARMHF_CC)
CROSS_CC-s390x       = $(CROSS_S390X_CC)
CROSS_CC-loongarch64 = $(CROSS_LOONGARCH64_CC)
CROSS_CC-ppc64le     = $(CROSS_PPC64LE_CC)

CROSS_OBJCOPY-aarch64     ?= $(or $(shell command -v aarch64-linux-gnu-objcopy),$(CROSS_OBJCOPY))
CROSS_OBJCOPY-riscv64     ?= $(or $(shell command -v riscv64-linux-gnu-objcopy),$(CROSS_OBJCOPY))
CROSS_OBJCOPY-armhf       ?= $(or $(shell command -v arm-linux-gnueabihf-objcopy),$(CROSS_OBJCOPY))
CROSS_OBJCOPY-s390x       ?= $(or $(shell command -v s390x-linux-gnu-objcopy),$(CROSS_OBJCOPY))
CROSS_OBJCOPY-loongarch64 ?= $(or $(shell command -v loongarch64-linux-gnu-objcopy),$(CROSS_OBJCOPY))
CROSS_OBJCOPY-ppc64le     ?= $(or $(shell command -v powerpc64le-linux-gnu-objcopy),$(CROSS_OBJCOPY))

define cross_rules
CROSS_TARGETS-$(1) := $$(addprefix $$(BIN)/c-$(1)-,$$(if $$(CROSS_VARIANTS-$(1)),$$(CROSS_VARIANTS-$(1)),$$(CROSS_VARIANTS-common))) \
	$$(if $$(filter $(1),aarch64 armhf riscv64),$$(BIN)/edge-$(1))

$$(BIN)/libwork-$(1)-O2-debugframe-split.so $$(BIN)/libwork-$(1)-O2-debugframe-split.so.debug &: src/c/libwork.c src/c/work.h | $$(BIN)
	$$(CROSS_CC-$(1)) $$(CROSS_CFLAGS-O2-debugframe-split) $$(CROSS_LDFLAGS-O2-debugframe-split) -fPIC -shared -Wl,-soname,libwork-$(1)-O2-debugframe-split.so -o $$(BIN)/libwork-$(1)-O2-debugframe-split.so $$<
	$$(call split_debug,$$(BIN)/libwork-$(1)-O2-debugframe-split.so,$$(CROSS_OBJCOPY-$(1)))

$$(BIN)/c-$(1)-O2-debugframe-split $$(BIN)/c-$(1)-O2-debugframe-split.debug &: src/c/workload.c src/c/work.h $$(BIN)/libwork-$(1)-O2-debugframe-split.so $$(BIN)/libwork-$(1)-O2-debugframe-split.so.debug
	$$(CROSS_CC-$(1)) $$(CROSS_CFLAGS-O2-debugframe-split) $$(CROSS_LDFLAGS-O2-debugframe-split) -pthread -o $$(BIN)/c-$(1)-O2-debugframe-split $$< \
		-L$$(BIN) -l:libwork-$(1)-O2-debugframe-split.so -Wl,-rpath,'$$$$ORIGIN'
	$$(call split_debug,$$(BIN)/c-$(1)-O2-debugframe-split,$$(CROSS_OBJCOPY-$(1)))

$$(BIN)/libwork-$(1)-%.so: src/c/libwork.c src/c/work.h | $$(BIN)
	$$(CROSS_CC-$(1)) $$(CROSS_CFLAGS-$$*) $$(CROSS_LDFLAGS-$$*) -fPIC -shared -Wl,-soname,libwork-$(1)-$$*.so -o $$@ $$<

$$(BIN)/c-$(1)-%: src/c/workload.c src/c/work.h $$(BIN)/libwork-$(1)-%.so
	$$(CROSS_CC-$(1)) $$(CROSS_CFLAGS-$$*) $$(CROSS_LDFLAGS-$$*) -pthread -o $$@ $$< \
		-L$$(BIN) -l:libwork-$(1)-$$*.so -Wl,-rpath,'$$$$ORIGIN'

cross-$(1): $$(CROSS_TARGETS-$(1))

check-cross-$(1): cross-$(1)
	python3 tools/check_cross.py $$(BIN) $(1)
endef

$(foreach a,$(CROSS_ARCHES),$(eval $(call cross_rules,$(a))))

$(BIN)/edge-aarch64: src/aarch64/edge_main.c src/aarch64/edge.S | $(BIN)
	$(CROSS_AARCH64_CC) -O2 -g -fno-optimize-sibling-calls -o $@ $^

$(BIN)/edge-armhf: src/arm/edge_main.c src/arm/edge.S | $(BIN)
	$(CROSS_ARMHF_CC) -O2 -g -marm -mfpu=vfpv3-d16 -fno-optimize-sibling-calls -o $@ $^

build/riscv64/save_restore.o: src/riscv64/save_restore.c
	mkdir -p $(@D)
	$(CROSS_RISCV64_CC) -Os -g0 $(NOCFI) -msave-restore -c -o $@ $<

$(BIN)/edge-riscv64: src/riscv64/edge_main.c src/riscv64/edge.S build/riscv64/save_restore.o | $(BIN)
	$(CROSS_RISCV64_CC) -O2 -g -fasynchronous-unwind-tables -fno-optimize-sibling-calls -o $@ $^

# Zcmp and Zcmt reuse Zcd encodings, so keep RV64GC startup code and libc out.
cross-riscv64: $(BIN)/edge-riscv64-zcmp $(BIN)/edge-riscv64-zcmp-wide \
	$(BIN)/edge-riscv64-zcmt $(BIN)/edge-riscv32-cjal $(BIN)/edge-riscv64-zicfiss

define riscv_standalone
$(BIN)/edge-riscv64-$(1): src/riscv64/$(2) | $(BIN)
	arch=$(3); \
	if ! $(CROSS_RISCV64_CC) $$$$arch -x assembler -c /dev/null -o /dev/null 2>/dev/null; then \
		arch="$(4)"; \
	fi; \
	$(CROSS_RISCV64_CC) $$$$arch -nostdlib -static -Wl,--eh-frame-hdr -o $$@ $$<
endef

$(eval $(call riscv_standalone,zcmp,zcmp.S,-march=rv64imafd_zca_zcmp,-march=rv64imafd_zca -DZCMP_RAW))
$(eval $(call riscv_standalone,zcmp-wide,zcmp_wide.S,-march=rv64imafd_zca_zcmp,-march=rv64imafd_zca -DZCMP_RAW))
$(eval $(call riscv_standalone,zicfiss,zicfiss.S,-march=rv64imafd_zicsr_zimop_zicfiss,-march=rv64imafd_zicsr -DZICFISS_RAW))
$(BIN)/edge-riscv64-zcmt: src/riscv64/zcmt.S | $(BIN)
	arch=-march=rv64ima_zicsr_zca_zcmt; \
	abi=-mabi=lp64; \
	probe=$$(mktemp); \
	if ! printf '.insn 2, 0xa082\n' | $(CROSS_RISCV64_CC) $$arch $$abi -x assembler -c -o $$probe - 2>/dev/null \
		|| ! readelf -A $$probe | grep -q _zcmt; then \
		arch="-march=rv64ima_zicsr_zca -DZCMT_RAW"; \
	fi; \
	rm -f $$probe; \
	$(CROSS_RISCV64_CC) $$arch $$abi -nostdlib -static -Wl,--eh-frame-hdr -o $@ $<

$(BIN)/edge-riscv32-cjal: src/riscv32/cjal.S | $(BIN)
	$(CROSS_RISCV32_CC) -march=rv32imac -mabi=ilp32 -nostdlib -static -Wl,--eh-frame-hdr -o $@ $<

# Standalone edges. Clang is the default so they build without a libc sysroot.
EDGE_S390X_CC ?= $(shell command -v s390x-linux-gnu-gcc >/dev/null && echo s390x-linux-gnu-gcc || echo "clang --target=s390x-linux-gnu -fuse-ld=lld")
EDGE_LOONGARCH64_CC ?= $(shell command -v loongarch64-linux-gnu-gcc >/dev/null && echo loongarch64-linux-gnu-gcc || echo "clang --target=loongarch64-linux-gnu -fuse-ld=lld")
EDGE_PPC64LE_CC ?= $(shell command -v powerpc64le-linux-gnu-gcc >/dev/null && echo powerpc64le-linux-gnu-gcc || echo "clang --target=powerpc64le-linux-gnu -fuse-ld=lld")

$(BIN)/edge-s390x: src/s390x/edge.S | $(BIN)
	$(EDGE_S390X_CC) -nostdlib -static -Wl,--no-eh-frame-hdr -o $@ $<

$(BIN)/edge-s390x-frames: src/s390x/frames.S | $(BIN)
	$(EDGE_S390X_CC) -nostdlib -static -Wl,--eh-frame-hdr -o $@ $<

$(BIN)/edge-loongarch64: src/loongarch64/edge.S | $(BIN)
	$(EDGE_LOONGARCH64_CC) -nostdlib -static -Wl,--eh-frame-hdr -o $@ $<

$(BIN)/edge-ppc64le: src/ppc64le/edge.S | $(BIN)
	$(EDGE_PPC64LE_CC) -nostdlib -static -Wl,--eh-frame-hdr -o $@ $<

$(BIN)/edge-ppc64le-savegpr: src/ppc64le/savegpr.S | $(BIN)
	$(EDGE_PPC64LE_CC) -nostdlib -static -Wl,--eh-frame-hdr -o $@ $<

check-arch-edges: $(BIN)/edge-s390x $(BIN)/edge-s390x-frames $(BIN)/edge-loongarch64 $(BIN)/edge-ppc64le $(BIN)/edge-ppc64le-savegpr
	python3 tools/check_cross.py $(BIN) edges

$(BIN)/edge-armhf-exidx: src/arm/exidx_hole.S | $(BIN)
	clang --target=arm-linux-gnueabihf -marm -nostdlib -static -fuse-ld=lld -o $@ $<

$(BIN)/edge-armhf-interwork: src/arm/interwork.S | $(BIN)
	clang --target=arm-linux-gnueabihf -marm -nostdlib -static -fuse-ld=lld -o $@ $<

$(BIN)/edge-armhf-ehabi: src/arm/ehabi_main.c src/arm/ehabi.S | $(BIN)
	clang --target=arm-linux-gnueabihf -marm -mfpu=vfpv3-d16 -O2 -ffreestanding -funwind-tables \
		-fno-asynchronous-unwind-tables -nostdlib -static -fuse-ld=lld -o $@ $^

$(BIN)/edge-x32: src/x32/edge.S | $(BIN)
	clang --target=x86_64-linux-gnux32 -mx32 -nostdlib -static -o $@ $<

$(BIN)/edge-aarch64-gcs: src/aarch64/gcs.S | $(BIN)
	clang --target=aarch64-linux-gnu -fuse-ld=lld -march=armv9-a+gcs -nostdlib -static -o $@ $<

AARCH64_EDGE_FLAGS := --target=aarch64-linux-gnu -fuse-ld=lld -nostdlib -static -ffreestanding \
	-O2 -fomit-frame-pointer -fno-optimize-sibling-calls -fasynchronous-unwind-tables

$(BIN)/edge-aarch64-sve: src/aarch64/sve.c | $(BIN)
	clang $(AARCH64_EDGE_FLAGS) -march=armv8-a+sve -o $@ $<

$(BIN)/edge-aarch64-sme: src/aarch64/sme.c | $(BIN)
	clang $(AARCH64_EDGE_FLAGS) -march=armv9-a+sme+sve -o $@ $<

$(BIN)/edge-aarch64-scs: src/aarch64/scs.c src/aarch64/scs_ra.S | $(BIN)
	clang $(AARCH64_EDGE_FLAGS) -fsanitize=shadow-call-stack -ffixed-x18 -o $@ $^

$(BIN)/edge-aarch64-pac-bkey: src/aarch64/pac_bkey.c src/aarch64/pac_pc.S | $(BIN)
	clang $(AARCH64_EDGE_FLAGS) -mbranch-protection=pac-ret+b-key -o $@ $^

$(BIN)/edge-aarch64-bigframe: src/aarch64/bigframe.c | $(BIN)
	clang $(AARCH64_EDGE_FLAGS) -o $@ $<

$(BIN)/edge-aarch64-sve-sig: src/aarch64/sve_sig.c src/aarch64/sve_sig_tramp.S | $(BIN)
	clang $(AARCH64_EDGE_FLAGS) -march=armv8-a+sve -o $@ $^

$(BIN)/cfi-jump: src/cfi/jump.c | $(BIN)
	clang -O2 -flto -fsanitize=cfi -fvisibility=hidden -fuse-ld=lld -o $@ $<

check-more-edges: $(BIN)/edge-armhf-exidx $(BIN)/edge-armhf-interwork $(BIN)/edge-armhf-ehabi $(BIN)/edge-x32 \
	$(BIN)/edge-aarch64-gcs $(BIN)/edge-aarch64-sve $(BIN)/edge-aarch64-scs \
	$(BIN)/edge-aarch64-pac-bkey $(BIN)/edge-aarch64-bigframe $(BIN)/edge-aarch64-sve-sig \
	$(BIN)/edge-aarch64-sme $(BIN)/cfi-jump
	python3 tools/check_cross.py $(BIN) more
	$(BIN)/cfi-jump 1 cfi_jump

clean:
	rm -rf $(BIN) build

.PHONY: all toolchain-cases m32-cases check-m32-cases same-address check-cases check-mold \
	check-arch-edges check-host-edges check-more-edges check-bolt check-dwfl-sources check-dwflst-sample check-dwflst-boundary clean \
	$(addprefix cross-,$(CROSS_ARCHES)) $(addprefix check-cross-,$(CROSS_ARCHES))
.SECONDARY:
.DELETE_ON_ERROR:
