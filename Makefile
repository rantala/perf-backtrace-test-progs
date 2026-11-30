# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Build all test program variants into bin/.
#
# C variants are named <program>-<compiler>-<flags>, e.g. c-gcc-O2 or
# corner-clang-Oz. Each c-* variant gets its own libwork-<variant>.so built
# with the same flags, found through an $ORIGIN rpath. The corner-* variants
# dlopen() libplugin-a.so and libplugin-b.so.

BIN := bin
GO ?= $(shell command -v go || echo /usr/local/go/bin/go)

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

all: $(ALL)

# Flags by variant, without the program prefix.
$(foreach o,$(GCC_OPTS),$(eval CFLAGS-gcc-$(o) := -$(o) -g))
$(foreach o,$(CLANG_OPTS),$(eval CFLAGS-clang-$(o) := -$(o) -g))
CFLAGS-gcc-O2-fp               := -O2 -g $(FP)
CFLAGS-gcc-O2-nopie            := -O2 -g
LDFLAGS-gcc-O2-nopie           := -no-pie
CFLAGS-gcc-O2-debugframe       := -O2 -g $(NOCFI)
# .debug_frame only in a separate file found through .gnu_debuglink
CFLAGS-gcc-O2-debugframe-split := -O2 -g $(NOCFI)
SPLIT-gcc-O2-debugframe-split  := 1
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

cc = $(if $(filter clang-%,$(1)),clang,gcc)

# Move the debug sections (including .debug_frame) of $(1) to $(1).debug.
define split_debug
	objcopy --only-keep-debug $(1) $(1).debug
	objcopy --strip-debug --add-gnu-debuglink=$(1).debug $(1)
endef

$(BIN):
	mkdir -p $@

$(BIN)/libwork-%.so: src/c/libwork.c src/c/work.h | $(BIN)
	$(call cc,$*) $(CFLAGS-$*) $(LDFLAGS-$*) -fPIC -shared -Wl,-soname,libwork-$*.so -o $@ $<
	$(if $(SPLIT-$*),$(call split_debug,$@))

$(BIN)/c-%: src/c/workload.c src/c/work.h $(BIN)/libwork-%.so
	$(call cc,$*) $(CFLAGS-$*) $(LDFLAGS-$*) -pthread -o $@ $< \
		-L$(BIN) -l:libwork-$*.so -Wl,-rpath,'$$ORIGIN'
	$(if $(SPLIT-$*),$(call split_debug,$@))

$(BIN)/c-gcc-O2-static: src/c/workload.c src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g -static -pthread -o $@ src/c/workload.c src/c/libwork.c

# Unlike ld.bfd, gold and lld, mold adds .eh_frame_hdr to static executables.
$(BIN)/c-gcc-O2-static-mold: src/c/workload.c src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g -static -pthread -fuse-ld=mold -o $@ src/c/workload.c src/c/libwork.c

$(BIN)/libplugin-%.so: src/c/plugin.c src/c/work.h | $(BIN)
	gcc -O2 -g -fPIC -shared -DPLUGIN_$(shell echo $* | tr a-z A-Z) -o $@ $<

$(BIN)/corner-%: src/c/corner.c src/c/work.h $(BIN)/libplugin-a.so $(BIN)/libplugin-b.so
	$(call cc,$*) $(CFLAGS-$*) $(LDFLAGS-$*) -pthread -o $@ $< -ldl -Wl,-rpath,'$$ORIGIN'

$(BIN)/cpp-%: src/cpp/workload.cpp | $(BIN)
	$(if $(filter clang-%,$*),clang++,g++) -std=c++20 -$(lastword $(subst -, ,$*)) -g \
		-pthread -o $@ $<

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

$(BIN)/go: src/go/main.go src/go/go.mod | $(BIN)
	cd src/go && $(GO) build -buildvcs=false -o ../../$@ .

$(BIN)/go-noopt: src/go/main.go src/go/go.mod | $(BIN)
	cd src/go && $(GO) build -buildvcs=false -gcflags=all='-N -l' -o ../../$@ .

$(BIN)/gocgo: src/gocgo/main.go src/gocgo/go.mod | $(BIN)
	cd src/gocgo && CGO_CFLAGS='-O2 -g' $(GO) build -buildvcs=false -o ../../$@ .

clean:
	rm -rf $(BIN) build

.PHONY: all clean
.SECONDARY:
