# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Tommi Rantala <tt.rantala@gmail.com>
#
# Build all test program variants into bin/.
#
# Each C variant gets its own copy of libwork.so built with the same flags,
# found through an $ORIGIN rpath.

BIN := bin
GO ?= $(shell command -v go || echo /usr/local/go/bin/go)

NOCFI := -fno-asynchronous-unwind-tables -fno-unwind-tables
FP    := -fno-omit-frame-pointer -mno-omit-leaf-frame-pointer

C_NAMES := c-gcc-O0 c-gcc-O2 c-gcc-O2-fp c-clang-O2 c-gcc-O2-nopie \
	   c-gcc-O2-debugframe c-gcc-O2-fp-nocfi
CPP_NAMES := cpp-gcc-O2 cpp-clang-O2

ALL := $(addprefix $(BIN)/,$(C_NAMES) c-gcc-O2-static $(CPP_NAMES) rust-release go)

all: $(ALL)

CFLAGS-c-gcc-O0            := -O0 -g
CFLAGS-c-gcc-O2            := -O2 -g
CFLAGS-c-gcc-O2-fp         := -O2 -g $(FP)
CFLAGS-c-clang-O2          := -O2 -g
CFLAGS-c-gcc-O2-nopie      := -O2 -g
LDFLAGS-c-gcc-O2-nopie     := -no-pie
CFLAGS-c-gcc-O2-debugframe := -O2 -g $(NOCFI)
CFLAGS-c-gcc-O2-fp-nocfi   := -O2 -g0 $(FP) $(NOCFI)

CC-c-clang-O2 := clang
cc = $(or $(CC-$(1)),gcc)

$(BIN):
	mkdir -p $@

$(BIN)/lib%.so: src/c/libwork.c src/c/work.h | $(BIN)
	$(call cc,$*) $(CFLAGS-$*) -fPIC -shared -o $@ $<

$(addprefix $(BIN)/,$(C_NAMES)): $(BIN)/%: src/c/workload.c src/c/work.h $(BIN)/lib%.so
	$(call cc,$*) $(CFLAGS-$*) $(LDFLAGS-$*) -pthread -o $@ $< \
		-L$(BIN) -l$* -Wl,-rpath,'$$ORIGIN'

$(BIN)/c-gcc-O2-static: src/c/workload.c src/c/libwork.c src/c/work.h | $(BIN)
	gcc -O2 -g -static -pthread -o $@ src/c/workload.c src/c/libwork.c

$(BIN)/cpp-gcc-O2: src/cpp/workload.cpp | $(BIN)
	g++ -O2 -g -pthread -o $@ $<

$(BIN)/cpp-clang-O2: src/cpp/workload.cpp | $(BIN)
	clang++ -O2 -g -pthread -o $@ $<

$(BIN)/rust-release: src/rust/src/main.rs src/rust/Cargo.toml | $(BIN)
	cargo build --quiet --release --manifest-path src/rust/Cargo.toml --target-dir build/rust
	cp build/rust/release/workload $@

$(BIN)/go: src/go/main.go src/go/go.mod | $(BIN)
	cd src/go && $(GO) build -buildvcs=false -o ../../$@ .

clean:
	rm -rf $(BIN) build

.PHONY: all clean
