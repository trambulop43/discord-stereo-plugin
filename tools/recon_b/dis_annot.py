"""Disassemble a function and annotate rip-relative lea targets that point at C strings.
   dis_annot.py <node> <rva_hex> [func|size_hex]"""
import sys, re
sys.path.insert(0, __file__.rsplit("tools", 1)[0] + "tools")
from recon_b.pelib import PE, disasm

pe = PE(sys.argv[1])
rva = int(sys.argv[2], 16)
arg = sys.argv[3] if len(sys.argv) > 3 else "func"
if arg == "func":
    f = pe.func_of(rva); rva, size = f[0], f[1] - f[0]
else:
    size = int(arg, 16)
rx = re.compile(r"\[rip ([+-]) (0x[0-9a-f]+)\]")
for ins in disasm(pe, rva, size):
    r = ins.address - pe.image_base
    note = ""
    m = rx.search(ins.op_str)
    if m:
        disp = int(m.group(2), 16) * (1 if m.group(1) == "+" else -1)
        tgt = r + ins.size + disp
        try:
            b = pe.read_rva(tgt, 80)
            s = b.split(b"\0")[0]
            if len(s) >= 3 and all(32 <= c < 127 or c in (9, 10, 13) for c in s):
                note = f"   ; \"{s.decode()[:70]}\""
            else:
                note = f"   ; -> {tgt:#x}"
        except Exception:
            pass
    print(f"{r:08x} [{pe.rva2off(r):08x}] {ins.bytes.hex(' '):<30} {ins.mnemonic} {ins.op_str}{note}")
