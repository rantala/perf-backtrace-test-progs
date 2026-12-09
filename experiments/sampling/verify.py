from pathlib import Path
from collections import Counter
import re
import subprocess

def addresses(program):
    out = subprocess.check_output(["nm", "-n", program], text=True)
    return {parts[2]: int(parts[0], 16) for line in out.splitlines()
            if len(parts := line.split()) == 3 and parts[1] in ("t", "T")}


def parse(path):
    events = {}
    for block in path.read_text().strip().split('\n\n'):
        header, *frames = block.splitlines()
        tid, stamp, event = header.split()
        chain = []
        for line in frames:
            addr, name, *_ = line.split()
            if int(addr, 16) < 1 << 63:
                chain.append((int(addr, 16), name))
        assert (tid, stamp) not in events, (tid, stamp)
        events[tid, stamp] = event, chain
    return events

# Red-zone output did not request nanoseconds; distinct samples can collide
# in one microsecond, so compare using hardware event and its own ordinal.
redzone_files = [
    Path(f"redzone-{side}-full.{backend}.txt")
    for side in ("above", "below")
    for backend in ("libdw", "libunwind")
]
for path in redzone_files:
    executable = path.name.split("-full.")[0]
    handler = addresses(executable)["rz_handler"]
    count = Counter()
    for block in path.read_text().strip().split('\n\n'):
        lines = block.splitlines()
        event = 'handler' if f"mem:{handler:#x}:x" in lines[0] else 'direct'
        chain = [line.split()[1] for line in lines[1:]]
        count[event, 'total'] += 1
        if 'rz_frame' in chain and chain[chain.index('rz_frame') + 1:][:2] == ['rz_caller','main']:
            count[event, 'caller-main'] += 1
    print(path, ' '.join(f'{evt}={count[evt,"caller-main"]}/{count[evt,"total"]}' for evt in ('direct','handler')))
    expected_direct = 0 if 'below' in path.name else 64
    assert (count['direct','caller-main'],count['handler','caller-main']) == (expected_direct,64)
    assert (count['direct','total'],count['handler','total']) == (64,64)

restart = addresses("restart")
for mode in ('on','off'):
    raw = {}
    for line in Path(f'restart-{mode}.raw.txt').read_text().splitlines():
        tid, stamp, event, *_ = line.split()
        ip = int(re.search(r'\bIP:(0x[\da-f]+)', line).group(1),16)
        sample_ip = int(line.split()[3],16)
        if event == 'context-switches:' and ip == restart["sr_after_syscall"]:
            assert sample_ip >= 1 << 63
            raw[tid,stamp] = 'switch'
        if event == f"mem:{restart['sr_handler']:#x}:x:":
            assert ip == sample_ip == restart["sr_handler"]
            raw[tid,stamp] = 'handler'
    for backend in ('libdw','libunwind'):
        events = parse(Path(f'restart-{mode}.{backend}.txt'))
        count = Counter()
        for key,kind in raw.items():
            event,chain = events[key]
            names = [name for addr,name in chain]
            point = (restart["sr_at_syscall"], "sr_at_syscall") if kind == 'handler' and mode == 'on' else (restart["sr_after_syscall"], "sr_after_syscall")
            if kind == 'switch':
                ok = bool(chain) and chain[0] == point and names[1:3] == ['sr_caller','main']
            else:
                ok = ('__restore_rt' in names and len(chain) > names.index('__restore_rt') + 1
                      and chain[names.index('__restore_rt') + 1] == point
                      and names[names.index('__restore_rt') + 2:][:2] == ['sr_caller','main'])
            count[kind,'total'] += 1
            count[kind,'exact'] += int(ok)
        print(mode, backend, ' '.join(f'{kind}={count[kind,"exact"]}/{count[kind,"total"]}' for kind in ('switch','handler')))
        # A blocked read may be scheduled out more than once.
        assert count['switch','exact'] == count['switch','total'] >= 32
        assert count['handler','exact'] == count['handler','total'] == 32
