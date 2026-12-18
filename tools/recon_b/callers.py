"""Find direct call/jmp rel32 callers of given function RVAs. callers.py <node> rva..."""
import re, struct, sys
sys.path.insert(0, __file__.rsplit("tools", 1)[0] + "tools")
from recon_b.pelib import PE
pe = PE(sys.argv[1]); targets = {int(a, 16) for a in sys.argv[2:]}
t = pe.sec(".text"); code = pe.data[t.raw:t.raw + t.rsize]
res = {x: [] for x in targets}
for m in re.finditer(rb"[\xe8\xe9]", code):
    p = m.start()
    if p + 5 > len(code): continue
    rel = struct.unpack_from("<i", code, p + 1)[0]
    tgt = t.rva + p + 5 + rel
    if tgt in targets:
        res[tgt].append((t.rva + p, code[p]))
for tg, lst in res.items():
    print(f"target {tg:#x}:")
    for r, op in lst:
        f = pe.func_of(r)
        print(f"   {'call' if op==0xe8 else 'jmp '} at {r:#x} (off {pe.rva2off(r):#x}) in func {f[0]:#x}" if f else f"   at {r:#x}")
