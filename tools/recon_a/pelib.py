"""Tiny PE helper + disassembly utilities for recon_a (static analysis only)."""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs

IMAGE_BASE = 0x180000000


@dataclass(frozen=True)
class Section:
    name: str
    rva: int
    vsize: int
    raw: int
    rsize: int


class PE:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        d = self.data
        pe = struct.unpack_from("<I", d, 0x3C)[0]
        assert d[pe:pe + 4] == b"PE\0\0"
        nsec = struct.unpack_from("<H", d, pe + 6)[0]
        optsz = struct.unpack_from("<H", d, pe + 20)[0]
        opt = pe + 24
        self.image_base = struct.unpack_from("<Q", d, opt + 24)[0]
        self.sections: list[Section] = []
        so = opt + optsz
        for i in range(nsec):
            o = so + 40 * i
            name = d[o:o + 8].rstrip(b"\0").decode()
            vs, va, rs, rp = struct.unpack_from("<IIII", d, o + 8)
            self.sections.append(Section(name, va, vs, rp, rs))
        # exception directory (RUNTIME_FUNCTION table)
        dd = opt + 112
        self.exc_rva, self.exc_size = struct.unpack_from("<II", d, dd + 3 * 8)
        self._funcs: list[tuple[int, int]] | None = None

    def sec(self, name: str) -> Section:
        for s in self.sections:
            if s.name == name:
                return s
        raise KeyError(name)

    def off2rva(self, off: int) -> int:
        for s in self.sections:
            if s.raw <= off < s.raw + s.rsize:
                return off - s.raw + s.rva
        raise ValueError(hex(off))

    def rva2off(self, rva: int) -> int:
        for s in self.sections:
            if s.rva <= rva < s.rva + max(s.vsize, s.rsize):
                o = rva - s.rva + s.raw
                if o < s.raw + s.rsize:
                    return o
        raise ValueError(hex(rva))

    def sec_of_rva(self, rva: int) -> Section | None:
        for s in self.sections:
            if s.rva <= rva < s.rva + s.vsize:
                return s
        return None

    # ---- function table ----------------------------------------------------
    @property
    def funcs(self) -> list[tuple[int, int]]:
        if self._funcs is None:
            n = self.exc_size // 12
            base = self.rva2off(self.exc_rva)
            out = []
            for i in range(n):
                b, e, _u = struct.unpack_from("<III", self.data, base + 12 * i)
                out.append((b, e))
            out.sort()
            self._funcs = out
        return self._funcs

    def func_of(self, rva: int) -> tuple[int, int] | None:
        import bisect
        fs = self.funcs
        i = bisect.bisect_right(fs, (rva, 1 << 62)) - 1
        if i >= 0 and fs[i][0] <= rva < fs[i][1]:
            return fs[i]
        return None

    # ---- searching ----------------------------------------------------------
    def find_all(self, needle: bytes) -> list[int]:
        return [m.start() for m in re.finditer(re.escape(needle), self.data)]

    def xrefs_to_rvas(self, targets: set[int] | frozenset[int]) -> dict[int, list[int]]:
        """Scan .text for rel32 fields (4 bytes at rva p, target = p+4+disp) hitting any target.
        Returns {target_rva: [rva_of_disp_field, ...]}. Covers lea/mov/call/jmp where the disp32
        is the last field of the instruction (instruction end = p+4)."""
        t = self.sec(".text")
        out: dict[int, list[int]] = {}
        base_off = t.raw
        n = t.rsize
        for phase in range(4):
            start = base_off + phase
            cnt = (n - phase) // 4
            mv = memoryview(self.data)[start:start + cnt * 4].cast("i")
            rva0 = t.rva + phase
            for k, disp in enumerate(mv):
                p = rva0 + 4 * k
                tgt = p + 4 + disp
                if tgt in targets:
                    out.setdefault(tgt, []).append(p)
        for v in out.values():
            v.sort()
        return out


def make_cs() -> Cs:
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    cs.skipdata = True
    return cs


def disasm(pe: PE, rva: int, size: int, cs: Cs | None = None):
    cs = cs or make_cs()
    off = pe.rva2off(rva)
    code = pe.data[off:off + size]
    return list(cs.disasm(code, IMAGE_BASE + rva))


def fmt_ins(i, pe: PE | None = None) -> str:
    b = " ".join(f"{x:02x}" for x in i.bytes)
    return f"{i.address - IMAGE_BASE:08x}  {b:<28} {i.mnemonic} {i.op_str}"
