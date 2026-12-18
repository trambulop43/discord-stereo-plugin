"""Shared signature machinery for RECON-B: spec -> pattern/patch -> JSON, plus a tiny matcher.

A spec names an instruction-aligned window of the ORIGINAL module (by RVA) and a list of byte
edits inside it.  Everything position-dependent (rip-relative disp32, rel8/rel32 branch operands)
is turned into `??` automatically from a capstone decode, so the pattern survives relinking as
long as the instruction stream itself is unchanged.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import capstone
from capstone import x86

from recon_b.pelib import PE

MODULE_SHA256 = "2051E34987BD16A1C937A0F100EB4E4FD81BC13721B94894C3B5714EFCDD95B7"
BUILD = "1.0.9274"


@dataclass
class Edit:
    rva: int
    expect: str          # hex of ORIGINAL bytes
    new: str             # hex of replacement bytes (same length)
    why: str = ""


@dataclass
class Spec:
    id: str
    feature: str
    description: str
    start: int           # RVA, instruction aligned
    end: int             # RVA exclusive, instruction aligned
    edits: list[Edit]
    notes: str
    extra_wild: list[tuple[int, int]] = field(default_factory=list)   # (rva, length)


def _auto_wild(pe: PE, start: int, end: int) -> set[int]:
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    code = pe.read_rva(start, end - start)
    wild: set[int] = set()
    pos = 0
    for ins in md.disasm(code, pe.image_base + start):
        assert ins.address - pe.image_base == start + pos, "decode desync"
        pos += ins.size
        rel = start + (ins.address - pe.image_base - start)
        # rip-relative memory operand
        for op in ins.operands:
            if op.type == x86.X86_OP_MEM and op.mem.base == x86.X86_REG_RIP:
                for i in range(ins.disp_size):
                    wild.add(rel + ins.disp_offset + i)
        # relative branches / calls
        if ins.group(capstone.CS_GRP_JUMP) or ins.group(capstone.CS_GRP_CALL):
            if ins.imm_size and ins.operands and ins.operands[0].type == x86.X86_OP_IMM:
                for i in range(ins.imm_size):
                    wild.add(rel + ins.imm_offset + i)
    assert pos == end - start, f"window not instruction aligned ({pos:#x} != {end-start:#x})"
    return wild


def build(pe: PE, spec: Spec) -> dict:
    orig = pe.read_rva(spec.start, spec.end - spec.start)
    wild = _auto_wild(pe, spec.start, spec.end)
    for r, n in spec.extra_wild:
        wild.update(range(r, r + n))
    edit_pos: dict[int, int] = {}
    for e in spec.edits:
        exp, new = bytes.fromhex(e.expect), bytes.fromhex(e.new)
        assert len(exp) == len(new), f"{spec.id}: edit length mismatch"
        got = pe.read_rva(e.rva, len(exp))
        assert got == exp, f"{spec.id}: bytes at {e.rva:#x} are {got.hex()} not {e.expect}"
        for i, b in enumerate(new):
            assert spec.start <= e.rva + i < spec.end
            assert (e.rva + i) not in wild, f"{spec.id}: edit overlaps wildcard at {e.rva+i:#x}"
            edit_pos[e.rva + i] = b
    pat, pch = [], []
    for i, b in enumerate(orig):
        r = spec.start + i
        pat.append("??" if r in wild else f"{b:02X}")
        if r in edit_pos and edit_pos[r] != b:
            pch.append(f"{edit_pos[r]:02X}")
        else:
            pch.append("??")
    return {
        "id": spec.id,
        "description": spec.description,
        "feature": spec.feature,
        "builds": [BUILD],
        "module_sha256": [MODULE_SHA256],
        "status": "unverified",
        "pattern": " ".join(pat),
        "patch": " ".join(pch),
        "expect_matches": 1,
        "notes": spec.notes,
    }


# ---- tiny matcher (independent of the core engine) -------------------------------------------
def compile_pattern(pattern: str) -> "re.Pattern[bytes]":
    toks = pattern.split()
    out = b""
    for t in toks:
        out += b"." if t == "??" else re.escape(bytes([int(t, 16)]))
    return re.compile(out, re.DOTALL)


def find_matches(data: bytes, pattern: str) -> list[int]:
    rx = compile_pattern(pattern)
    res, pos = [], 0
    while True:
        m = rx.search(data, pos)
        if not m:
            return res
        res.append(m.start())
        pos = m.start() + 1


def apply_patch_bytes(orig: bytes, patch: str) -> bytes:
    toks = patch.split()
    assert len(toks) == len(orig)
    return bytes(o if t == "??" else int(t, 16) for o, t in zip(orig, toks))


def patched_pattern(pattern: str, patch: str) -> str:
    """Pattern that matches the region AFTER the patch is applied (for idempotency checks)."""
    return " ".join(p if q == "??" else q for p, q in zip(pattern.split(), patch.split()))


def write_json(sig: dict, outdir: Path) -> Path:
    p = outdir / f"{sig['id']}.json"
    p.write_text(json.dumps(sig, indent=2) + "\n", encoding="utf-8")
    return p
