"""Resolve MSVC RTTI type-descriptor names -> COL -> vtable(s) -> first N vfunc RVAs.
usage: python -I rtti.py <node> <substring-of-mangled-name> [nfuncs]"""
import struct, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pelib import PE, IMAGE_BASE

pe = PE(sys.argv[1])
needle = sys.argv[2].encode()
nf = int(sys.argv[3]) if len(sys.argv) > 3 else 6
rd = pe.sec(".rdata"); dt = pe.sec(".data")
for name_off in pe.find_all(needle):
    td_off = name_off
    # walk back to ".?A" start
    while pe.data[td_off:td_off+3] != b".?A":
        td_off -= 1
    name = pe.data[td_off:pe.data.index(b"\0", td_off)].decode()
    td_rva = pe.off2rva(td_off) - 0x10
    print("TD", hex(td_rva), name)
    # COLs: dword at +12 == td_rva, dword at +0 == 1 (x64 signature)
    pat = struct.pack("<I", td_rva)
    for s in (rd, dt):
        base = s.raw
        blob = pe.data[s.raw:s.raw+s.rsize]
        i = 0
        while True:
            i = blob.find(pat, i)
            if i < 0: break
            col_off = s.raw + i - 12
            if col_off >= 0 and struct.unpack_from("<I", pe.data, col_off)[0] in (0, 1):
                col_rva = pe.off2rva(col_off)
                col_va = IMAGE_BASE + col_rva
                # find vtables: 8-byte absolute pointer to COL
                cpat = struct.pack("<Q", col_va)
                for s2 in (rd, dt):
                    b2 = pe.data[s2.raw:s2.raw+s2.rsize]
                    j = 0
                    while True:
                        j = b2.find(cpat, j)
                        if j < 0: break
                        vt_rva = pe.off2rva(s2.raw + j) + 8
                        fl = []
                        for k in range(nf):
                            v = struct.unpack_from("<Q", pe.data, s2.raw + j + 8 + 8*k)[0]
                            if IMAGE_BASE <= v < IMAGE_BASE + 0x2000000:
                                fl.append(hex(v - IMAGE_BASE))
                            else:
                                break
                        print("  COL", hex(col_rva), "vtable", hex(vt_rva), fl)
                        j += 1
            i += 1
