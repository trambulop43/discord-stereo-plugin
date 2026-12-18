"""Disassemble a range: python -I dis.py <node> <rva_start> <rva_end_or_+len> [--syms]
Annotates rip-relative targets with strings / section info."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capstone.x86 import X86_OP_MEM, X86_REG_RIP  # noqa: E402
from pelib import IMAGE_BASE, PE, fmt_ins, make_cs  # noqa: E402


def peek_string(pe: PE, rva: int) -> str | None:
    try:
        off = pe.rva2off(rva)
    except ValueError:
        return None
    b = pe.data[off:off + 80]
    n = b.find(b"\0")
    if n >= 4:
        t = b[:n]
        if all(32 <= c < 127 or c in (9, 10) for c in t):
            return t.decode()
    return None


def annotate(pe: PE, i) -> str:
    notes = []
    if i.id == 0:
        return ""
    for op in i.operands:
        if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
            tgt = i.address + i.size + op.mem.disp - IMAGE_BASE
            s = peek_string(pe, tgt)
            sec = pe.sec_of_rva(tgt)
            notes.append(f"-> {tgt:#x} [{sec.name if sec else '?'}]" + (f' "{s}"' if s else ""))
    if i.mnemonic in ("call", "jmp") and i.op_str.startswith("0x"):
        tgt = int(i.op_str, 16) - IMAGE_BASE
        notes.append(f"-> {tgt:#x}")
    return ("   ; " + "; ".join(notes)) if notes else ""


def main(argv):
    pe = PE(argv[1])
    a = int(argv[2], 16)
    b = argv[3]
    end = a + int(b[1:], 16) if b.startswith("+") else int(b, 16)
    cs = make_cs()
    off = pe.rva2off(a)
    code = pe.data[off:off + (end - a)]
    for i in cs.disasm(code, IMAGE_BASE + a):
        print(fmt_ins(i) + annotate(pe, i))


if __name__ == "__main__":
    main(sys.argv)
