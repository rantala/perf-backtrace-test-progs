#!/usr/bin/env bash
# Replay the fixed captures with and without the packaged Win64 routines' CFI.
set -euo pipefail
: "${PERF:?Set PERF to a dual-backend perf build}"
: "${REPO:=$(git rev-parse --show-toplevel)}"
: "${LIBFFI_SRC:?Set LIBFFI_SRC to a libffi source tree containing src/x86/win64.S}"
export REPO PERF
capture_dir=$(realpath "${1:-$(dirname "$0")}")
dso=$(ldd "$capture_dir/ffi-matrix" | awk '/libffi\.so/ {print $3; exit}')
dso=$(realpath "$dso")
archive=$(gcc -print-file-name=libffi_pic.a)
work=$(mktemp -d /tmp/perf-ffi-metadata.XXXXXX)
cd "$work"
printf 'Metadata controls %s\n' "$work"
ar p "$archive" win64.o > packaged.o
cat > fficonfig.h <<'HEADER'
#define HAVE_AS_CFI_PSEUDO_OP 1
#define FFI_HIDDEN(name) .hidden name
HEADER
gcc -c -fPIC -fcf-protection=full -I . -I "$LIBFFI_SRC/include" \
    "$LIBFFI_SRC/src/x86/win64.S" -o assembled.o
objcopy -O binary --only-section=.text packaged.o packaged.text
objcopy -O binary --only-section=.text assembled.o assembled.text
objcopy -O binary --only-section=.text "$dso" original.text
cmp packaged.text assembled.text
text_base=$(python3 - "$dso" <<'PY'
from pathlib import Path
import re, subprocess, sys
def text_relocations(filename):
    listing = subprocess.check_output(["readelf", "-rW", filename], text=True)
    group = listing.split("Relocation section '.rela.text'", 1)[1].split("\n\n")[0]
    return re.findall(r"^([0-9a-f]+)\s+\S+\s+(R_X86_64_PLT32)\s+\S+\s+(\S+ - 4)$", group, re.M)

pkg = Path("packaged.text").read_bytes()
dso = Path("original.text").read_bytes()
relocs = text_relocations("packaged.o")
assert len(relocs) == 4 and relocs == text_relocations("assembled.o"), "different text relocations"
fixups = {int(off, 16) + byte for off, _, _ in relocs for byte in range(4)}
head = pkg[:min(fixups)]
assert dso.count(head) == 1, "cannot locate the Win64 routines uniquely"
pos = dso.index(head)
assert all(dso[pos+i] == value for i, value in enumerate(pkg) if i not in fixups), "different instructions in the shared object"
sections = subprocess.check_output(["readelf", "-SW", sys.argv[1]], text=True)
base = int(re.search(r"\[\s*\d+\]\s+\.text\s+PROGBITS\s+([0-9a-f]+)", sections)[1], 16)
print(hex(base + pos))
PY
)
ld --section-start=.text="$text_base" --unresolved-symbols=ignore-all \
    -e ffi_call_win64 -o linked.elf assembled.o
objcopy --dump-section .debug_frame=frame.bin linked.elf
mkdir present absent
name=$(basename "$dso")
objcopy --add-section .debug_frame=frame.bin --set-section-alignment .debug_frame=8 \
    "$dso" "present/$name"
objcopy -O binary --only-section=.text "present/$name" augmented.text
cmp original.text augmented.text
ln -s "$dso" "absent/$name"
for layout in absent present; do
    ln -s "$capture_dir/ffi-matrix" "$layout/"
    while read -r lib; do
        ln -s "$(realpath "$lib")" "$layout/"
    done < <(ldd "$capture_dir/ffi-matrix" | awk '/libc\.so/ {print $3} /ld-linux/ {print $1}')
    CHECK_SYMFS="$work/$layout,flat" python3 "$capture_dir/check.py" ms-closure ms-both \
        | tee "$layout.txt"
done
