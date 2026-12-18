"""List printable ASCII strings in the target matching a regex (case-insens), with RVA.
usage: python -I strscan.py <node> <regex> [maxlen]"""
import re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pelib import PE

pe = PE(sys.argv[1])
rx = re.compile(sys.argv[2].encode(), re.I)
maxlen = int(sys.argv[3]) if len(sys.argv) > 3 else 160
for m in re.finditer(rb"[\x20-\x7e\t\n]{4,}", pe.data):
    s = m.group()
    if rx.search(s):
        try:
            rva = pe.off2rva(m.start())
        except ValueError:
            continue
        print(f"{rva:#010x} off={m.start():#x} {s[:maxlen]!r}")
