"""Find strings of interest in discord_voice.node and their rip-relative xrefs in .text."""
import sys, time
sys.path.insert(0, __file__.rsplit("tools", 1)[0] + "tools")
from recon_b.pelib import PE, find_all, rip_xrefs_scan

def main(path, needles):
    pe = PE(path)
    hits = {}
    for n in needles:
        for off in find_all(pe.data, n.encode()):
            hits.setdefault(n, []).append(off)
    targets = {}
    for n, offs in hits.items():
        for off in offs:
            # walk back to string start (previous NUL)
            s = off
            while pe.data[s - 1] != 0 and s > 0:
                s -= 1
            try:
                targets[pe.off2rva(s)] = (n, s)
            except ValueError:
                pass
    t0 = time.time()
    xr = rip_xrefs_scan(pe, set(targets))
    for tg, (n, s) in sorted(targets.items()):
        end = pe.data.index(b"\0", s)
        print(f"{n!r}: str rva {tg:#x} off {s:#x}  {pe.data[s:min(end,s+120)]!r}")
        for x in xr.get(tg, []):
            f = pe.func_of(x)
            print(f"    xref disp@ {x:#x} (off {pe.rva2off(x):#x}) func {f[0]:#x}-{f[1]:#x}" if f else f"    xref disp@ {x:#x}")
    print("scan s", round(time.time() - t0, 1))

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
