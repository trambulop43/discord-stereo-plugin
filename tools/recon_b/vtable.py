"""Dump qword entries at an RVA: vtable.py <node> <rva_hex> [count]"""
import struct, sys
sys.path.insert(0, __file__.rsplit("tools", 1)[0] + "tools")
from recon_b.pelib import PE
pe = PE(sys.argv[1]); rva = int(sys.argv[2], 16); n = int(sys.argv[3]) if len(sys.argv) > 3 else 6
for i in range(n):
    v = struct.unpack("<Q", pe.read_rva(rva + 8 * i, 8))[0]
    r = v - pe.image_base
    f = pe.func_of(r) if 0 < r < 0x2000000 else None
    print(f"[{rva+8*i:#x}] {v:#x} rva {r:#x}", f"func {f[0]:#x}" if f else "")
