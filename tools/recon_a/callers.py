"""Find direct E8/E9 callers/jumpers of target function RVAs. usage: callers.py <node> <rva> [<rva>...]"""
import struct, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pelib import PE

pe = PE(sys.argv[1])
tg = {int(a, 16) for a in sys.argv[2:]}
t = pe.sec(".text")
d = pe.data
res = {x: [] for x in tg}
# scan for E8/E9 opcodes followed by rel32
import re
for m in re.finditer(rb"[\xe8\xe9]", d[t.raw:t.raw + t.rsize]):
    o = t.raw + m.start()
    if o + 5 > t.raw + t.rsize:
        continue
    rel = struct.unpack_from("<i", d, o + 1)[0]
    rva = t.rva + m.start()
    tgt = rva + 5 + rel
    if tgt in tg:
        res[tgt].append((rva, d[o]))
for x in sorted(tg):
    print(hex(x))
    for rva, op in res[x]:
        f = pe.func_of(rva)
        print("   ", "call" if op == 0xe8 else "jmp ", hex(rva), "in", (hex(f[0]), hex(f[1])) if f else None)
