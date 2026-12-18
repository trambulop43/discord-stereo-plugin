"""Disassemble a function or range: dis.py <node> <rva_hex> [size_hex|func] [--mark rva,...]"""
import sys
sys.path.insert(0, __file__.rsplit("tools", 1)[0] + "tools")
from recon_b.pelib import PE, fmt

def main():
    pe = PE(sys.argv[1])
    rva = int(sys.argv[2], 16)
    arg = sys.argv[3] if len(sys.argv) > 3 else "func"
    if arg == "func":
        f = pe.func_of(rva)
        assert f, "no function"
        rva, size = f[0], f[1] - f[0]
    else:
        size = int(arg, 16)
    mark = set()
    if "--mark" in sys.argv:
        mark = {int(x, 16) for x in sys.argv[sys.argv.index("--mark") + 1].split(",")}
    print(fmt(pe, rva, size, mark))

main()
