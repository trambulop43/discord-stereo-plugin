"""Find 32-bit immediates in .text and print containing function + instruction context."""
import sys, struct
sys.path.insert(0, __file__.rsplit("tools", 1)[0] + "tools")
from recon_b.pelib import PE, find_all, disasm

def main():
    pe = PE(sys.argv[1])
    t = pe.sec(".text")
    for a in sys.argv[2:]:
        v = int(a, 0)
        needle = struct.pack("<I", v)
        offs = [o for o in find_all(pe.data[t.raw:t.raw + t.rsize], needle)]
        print(f"== {v} ({v:#x}): {len(offs)} raw hits")
        for o in offs:
            rva = t.rva + o
            f = pe.func_of(rva)
            # decode instruction containing it: try start points back up to 8 bytes
            ctx = ""
            for back in range(1, 9):
                st = rva - back
                ins = disasm(pe, st, 16)
                for i in ins:
                    r = i.address - pe.image_base
                    if r == st and r + i.size >= rva + 4 and r < rva:
                        ctx = f"{i.mnemonic} {i.op_str}"
                        break
                if ctx:
                    break
            print(f"  rva {rva:#x} off {pe.rva2off(rva):#x} func {f[0]:#x} : {ctx}" if f else f"  rva {rva:#x} nofunc : {ctx}")

main()
