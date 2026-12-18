"""Minimal PE helper for recon (no pefile dependency). Static analysis only."""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from pathlib import Path

import capstone


@dataclass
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
        assert struct.unpack_from("<H", d, opt)[0] == 0x20B
        self.image_base = struct.unpack_from("<Q", d, opt + 24)[0]
        self.sections: list[Section] = []
        so = opt + optsz
        for i in range(nsec):
            o = so + 40 * i
            name = d[o:o + 8].rstrip(b"\0").decode()
            vs, va, rs, rp = struct.unpack_from("<IIII", d, o + 8)
            self.sections.append(Section(name, va, vs, rp, rs))
        # exception dir (RUNTIME_FUNCTION table) for function boundaries
        ddo = opt + 112
        self.exc_rva, self.exc_size = struct.unpack_from("<II", d, ddo + 3 * 8)
        self._funcs: list[tuple[int, int]] | None = None

    def sec(self, name: str) -> Section:
        for s in self.sections:
            if s.name == name:
                return s
        raise KeyError(name)

    def rva2off(self, rva: int) -> int:
        for s in self.sections:
            if s.rva <= rva < s.rva + max(s.vsize, s.rsize):
                return rva - s.rva + s.raw
        raise ValueError(hex(rva))

    def off2rva(self, off: int) -> int:
        for s in self.sections:
            if s.raw <= off < s.raw + s.rsize:
                return off - s.raw + s.rva
        raise ValueError(hex(off))

    def read_rva(self, rva: int, n: int) -> bytes:
        o = self.rva2off(rva)
        return self.data[o:o + n]

    @property
    def funcs(self) -> list[tuple[int, int]]:
        """Sorted (begin_rva, end_rva) from .pdata."""
        if self._funcs is None:
            o = self.rva2off(self.exc_rva)
            n = self.exc_size // 12
            out = []
            for i in range(n):
                b, e, _u = struct.unpack_from("<III", self.data, o + 12 * i)
                out.append((b, e))
            out.sort()
            self._funcs = out
        return self._funcs

    def func_of(self, rva: int) -> tuple[int, int] | None:
        import bisect
        fs = self.funcs
        i = bisect.bisect_right(fs, (rva, 1 << 62)) - 1
        while i >= 0:
            b, e = fs[i]
            if b <= rva < e:
                return (b, e)
            if i > 0 and fs[i - 1][1] > rva:
                i -= 1
                continue
            break
        return None


_md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
_md.detail = False
_md.skipdata = True


def disasm(pe: PE, rva: int, size: int, base_is_rva: bool = True):
    code = pe.read_rva(rva, size)
    return list(_md.disasm(code, pe.image_base + rva))


def fmt(pe: PE, rva: int, size: int, mark: set[int] | None = None) -> str:
    lines = []
    for ins in disasm(pe, rva, size):
        r = ins.address - pe.image_base
        off = pe.rva2off(r)
        m = "=>" if mark and r in mark else "  "
        lines.append(f"{m} {r:08x} [{off:08x}] {ins.bytes.hex(' '):<28} {ins.mnemonic} {ins.op_str}")
    return "\n".join(lines)


def find_all(data: bytes, needle: bytes) -> list[int]:
    out, i = [], 0
    while True:
        i = data.find(needle, i)
        if i < 0:
            return out
        out.append(i)
        i += 1


def rip_xrefs_scan(pe: PE, targets: set[int]) -> dict[int, list[int]]:
    """Scan .text for a disp32 that resolves (as rip-relative, assuming 0/1/4 trailing imm
    bytes) to any target RVA. Returns target -> sorted RVAs of the disp32 field.
    May contain false positives (random bytes); callers must verify with disassembly."""
    from array import array
    t = pe.sec(".text")
    base = pe.data[t.raw:t.raw + t.rsize]
    want: dict[int, list[tuple[int, int]]] = {}
    for tg in targets:
        for k in (0, 1, 4):
            want.setdefault(tg - 4 - k, []).append((tg, k))
    out: dict[int, list[int]] = {}
    for j in range(4):
        chunk = base[j:]
        chunk = chunk[: len(chunk) // 4 * 4]
        arr = array("i")
        arr.frombytes(chunk)
        start = t.rva + j
        for i, v in enumerate(arr):
            key = v + start + 4 * i
            if key in want:
                for tg, _k in want[key]:
                    out.setdefault(tg, []).append(start + 4 * i)
    for v in out.values():
        v.sort()
    return out
