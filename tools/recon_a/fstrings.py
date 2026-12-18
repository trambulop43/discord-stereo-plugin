"""List strings referenced (RIP-relative) from a function range. usage: fstrings.py <node> <start> <end>"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from capstone.x86 import X86_OP_MEM, X86_REG_RIP
from pelib import IMAGE_BASE, PE, make_cs
from disrange import peek_string

pe = PE(sys.argv[1]); a = int(sys.argv[2], 16); b = int(sys.argv[3], 16)
cs = make_cs()
off = pe.rva2off(a)
for i in cs.disasm(pe.data[off:off + b - a], IMAGE_BASE + a):
    if i.id == 0: continue
    for op in i.operands:
        if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
            t = i.address + i.size + op.mem.disp - IMAGE_BASE
            s = peek_string(pe, t)
            if s:
                print(f"{i.address-IMAGE_BASE:#x}: {s[:100]!r}")
