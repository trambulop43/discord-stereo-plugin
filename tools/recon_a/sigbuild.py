"""Build wildcard byte signatures from a known-good site in the target binary.

A region (RVA .. RVA+len, instruction aligned) is disassembled with capstone and:
  * RIP-relative disp32            -> ?? ?? ?? ??   (always)
  * relative call/jmp/jcc targets  -> ?? (rel8 or rel32)  (always)
  * [rsp/rbp + disp]               -> ?? (frame layout moves between builds)  (frame=True)
  * any other memory disp          -> ?? (struct layout)  (struct=True)
Everything else (opcodes, ModRM, immediates, small constants) stays literal.

Then the pattern is checked for uniqueness over the whole file and emitted as JSON.
usage: see main() / build_all.py
"""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capstone import CS_GRP_CALL, CS_GRP_JUMP  # noqa: E402
from capstone.x86 import X86_OP_MEM, X86_REG_RBP, X86_REG_RIP, X86_REG_RSP  # noqa: E402
from pelib import IMAGE_BASE, PE, make_cs  # noqa: E402


@dataclass
class Region:
    rva: int
    length: int
    frame: bool = True      # wildcard [rsp/rbp+disp]
    struct: bool = False    # wildcard every other memory displacement as well
    keep: tuple[int, ...] = ()  # rva offsets (absolute RVAs) of bytes to force-literal


def tokenize(pe: PE, reg: Region) -> list[str]:
    cs = make_cs()
    off = pe.rva2off(reg.rva)
    code = pe.data[off:off + reg.length]
    toks = [f"{b:02X}" for b in code]
    n = 0
    for i in cs.disasm(code, IMAGE_BASE + reg.rva):
        if i.id == 0:
            raise ValueError(f"undecodable byte at {i.address - IMAGE_BASE:#x}")
        n += i.size
        wild: list[tuple[int, int]] = []
        rel_branch = (CS_GRP_JUMP in i.groups or CS_GRP_CALL in i.groups) and i.imm_size
        if rel_branch and i.operands and i.operands[0].type == 2:  # X86_OP_IMM
            wild.append((i.imm_offset, i.imm_size))
        for op in i.operands:
            if op.type == X86_OP_MEM and i.disp_size:
                base = op.mem.base
                if base == X86_REG_RIP:
                    wild.append((i.disp_offset, i.disp_size))
                elif base in (X86_REG_RSP, X86_REG_RBP) and reg.frame:
                    wild.append((i.disp_offset, i.disp_size))
                elif reg.struct:
                    wild.append((i.disp_offset, i.disp_size))
        base_pos = i.address - IMAGE_BASE - reg.rva
        for o, s in wild:
            for k in range(s):
                if (reg.rva + base_pos + o + k) not in reg.keep:
                    toks[base_pos + o + k] = "??"
    if n != reg.length:
        raise ValueError(f"region not instruction aligned: decoded {n} of {reg.length}")
    return toks


def to_regex(tokens: list[str]) -> re.Pattern[bytes]:
    parts = []
    for t in tokens:
        parts.append(b"." if t == "??" else re.escape(bytes([int(t, 16)])))
    return re.compile(b"".join(parts), re.S)


def find_matches(data: bytes, tokens: list[str]) -> list[int]:
    rx = to_regex(tokens)
    out = []
    pos = 0
    while True:
        m = rx.search(data, pos)
        if not m:
            break
        out.append(m.start())
        pos = m.start() + 1
    return out


def make_patch(tokens: list[str], edits: dict[int, str]) -> list[str]:
    """edits: {index_into_pattern: 'HH'}; everything else '??' (keep)."""
    p = ["??"] * len(tokens)
    for k, v in edits.items():
        p[k] = v
    return p
