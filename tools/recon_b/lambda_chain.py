"""For a Discord::SetX wrapper, list vtables it builds (lea rip) and what vtable[1] (Run) calls/jumps to.
   lambda_chain.py <node> <wrapper_rva_hex>"""
import re, struct, sys
sys.path.insert(0, __file__.rsplit("tools", 1)[0] + "tools")
from recon_b.pelib import PE, disasm

pe = PE(sys.argv[1]); rva = int(sys.argv[2], 16)
f = pe.func_of(rva)
rd = pe.sec(".rdata")
seen = set()
for ins in disasm(pe, f[0], f[1] - f[0]):
    if ins.mnemonic != "lea": continue
    m = re.search(r"\[rip ([+-]) (0x[0-9a-f]+)\]", ins.op_str)
    if not m: continue
    tgt = ins.address - pe.image_base + ins.size + int(m.group(2), 16) * (1 if m.group(1) == "+" else -1)
    if not (rd.rva <= tgt < rd.rva + rd.vsize) or tgt in seen: continue
    q = struct.unpack("<QQ", pe.read_rva(tgt, 16))
    ok = all(0 < v - pe.image_base < 0xd96000 for v in q)
    if not ok: continue
    seen.add(tgt)
    run = q[1] - pe.image_base
    rf = pe.func_of(run) or (run, run + 0x60)
    tails = []
    for i in disasm(pe, rf[0], rf[1] - rf[0]):
        if i.mnemonic in ("call", "jmp") and i.op_str.startswith("0x"):
            tails.append(f"{i.mnemonic} {int(i.op_str,16)-pe.image_base:#x}")
    print(f"wrapper {f[0]:#x}: vtable {tgt:#x} -> Run {run:#x}; direct call/jmp targets in Run: {tails}")
