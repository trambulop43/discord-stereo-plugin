"""List printable C strings containing a (case-insens) regex, with rva/off. grep_strings.py <node> <regex> [max]"""
import re, sys
sys.path.insert(0, __file__.rsplit("tools", 1)[0] + "tools")
from recon_b.pelib import PE

pe = PE(sys.argv[1])
rx = re.compile(sys.argv[2].encode(), re.I)
mx = int(sys.argv[3]) if len(sys.argv) > 3 else 400
n = 0
for m in re.finditer(rb"[\x20-\x7e\t\r\n]{4,}", pe.data):
    s = m.group()
    if rx.search(s):
        try:
            rva = pe.off2rva(m.start())
        except ValueError:
            continue
        print(f"{rva:#09x} off {m.start():#09x} {s[:200]!r}")
        n += 1
        if n >= mx:
            break
