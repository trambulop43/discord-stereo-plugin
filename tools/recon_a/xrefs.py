"""Find strings in the target binary and the .text code that references them.

usage: python -I tools/recon_a/xrefs.py <node> <string> [<string> ...]
Each string is searched as an ASCII substring; the start of every NUL-delimited string that
contains it is used as an xref target (RIP-relative disp32 scan).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pelib import IMAGE_BASE, PE  # noqa: E402


def string_starts(pe: PE, needle: bytes):
    out = []
    for off in pe.find_all(needle):
        s = off
        while s > 0 and pe.data[s - 1] != 0 and off - s < 400:
            s -= 1
        e = pe.data.index(b"\0", off)
        out.append((s, e))
    return out


def main(argv):
    pe = PE(argv[1])
    targets = {}
    for needle in argv[2:]:
        for s, e in string_starts(pe, needle.encode()):
            try:
                rva = pe.off2rva(s)
            except ValueError:
                continue
            targets[rva] = (s, pe.data[s:e][:120])
    refs = pe.xrefs_to_rvas(frozenset(targets))
    for rva, (off, txt) in sorted(targets.items()):
        print(f"STR rva={rva:#x} off={off:#x} {txt!r}")
        for p in refs.get(rva, []):
            f = pe.func_of(p)
            fs = f"func {f[0]:#x}-{f[1]:#x}" if f else "nofunc"
            print(f"   xref at rva {p - 3:#x} (disp@{p:#x}) {fs}")


if __name__ == "__main__":
    main(sys.argv)
