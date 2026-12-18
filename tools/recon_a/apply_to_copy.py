"""Apply the recon_a signatures to a COPY of the module and show before/after disassembly.

usage: python -I tools/recon_a/apply_to_copy.py <discord_voice.node.orig> [--out recon_work/discord_voice.node.patched]
                                                [--sigs DIR] [--context N]

* never touches the input file or any live Discord install
* uses its own tiny matcher (same semantics as CONTRACTS.md: hex bytes, ?? wildcard, ?? in patch = keep)
* refuses to patch when a signature does not match exactly expect_matches times, or when two
  signatures' patched bytes overlap
* prints, per signature: file offset / RVA, byte diff, and the disassembly of the changed
  instructions (+/- N instructions of context) before and after
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pelib import IMAGE_BASE, PE, fmt_ins, make_cs  # noqa: E402

PREFIXES = ("stereo-", "highpass-")


def tokens(s: str) -> list[str]:
    return s.split()


def to_regex(pattern: str) -> re.Pattern[bytes]:
    parts = [b"." if t == "??" else re.escape(bytes([int(t, 16)])) for t in tokens(pattern)]
    return re.compile(b"".join(parts), re.S)


def find_all(data: bytes, pattern: str) -> list[int]:
    rx = to_regex(pattern)
    out, pos = [], 0
    while (m := rx.search(data, pos)):
        out.append(m.start())
        pos = m.start() + 1
    return out


def disasm_lines(pe: PE, data: bytes, off: int, length: int, mark: set[int]) -> list[tuple[int, str]]:
    cs = make_cs()
    rva = pe.off2rva(off)
    res = []
    for i in cs.disasm(data[off:off + length], IMAGE_BASE + rva):
        io = off + (i.address - IMAGE_BASE - rva)
        hit = any(io <= m < io + i.size for m in mark)
        res.append((io, ("=> " if hit else "   ") + fmt_ins(i)))
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("node")
    ap.add_argument("--out", default=None)
    ap.add_argument("--sigs", default=str(Path(__file__).resolve().parents[2] / "src" / "stereopatch" / "signatures"))
    ap.add_argument("--context", type=int, default=3)
    a = ap.parse_args()

    src = Path(a.node)
    out = Path(a.out) if a.out else Path(__file__).resolve().parents[2] / "recon_work" / "discord_voice.node.patched"
    if out.resolve() == src.resolve():
        print("refusing to overwrite the input")
        return 2
    if "Discord" in str(out) and "recon_work" not in str(out):
        print("refusing to write anywhere that looks like a Discord install")
        return 2

    pe = PE(src)
    orig = pe.data
    sha = hashlib.sha256(orig).hexdigest().upper()
    sigs = []
    for f in sorted(Path(a.sigs).glob("*.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        if j["id"].startswith(PREFIXES):
            sigs.append(j)
    print(f"input sha256 {sha}\n{len(sigs)} signatures from {a.sigs}\n")

    buf = bytearray(orig)
    plan = []  # (sig, off, [(abs_off, old, new)])
    claimed: dict[int, str] = {}
    for s in sigs:
        if sha not in [x.upper() for x in s["module_sha256"]]:
            print(f"[{s['id']}] SKIP: module hash not in module_sha256")
            continue
        pt, ht = tokens(s["pattern"]), tokens(s["patch"])
        assert len(pt) == len(ht), f"{s['id']}: pattern/patch length differ"
        hits = find_all(orig, s["pattern"])
        if len(hits) != s["expect_matches"]:
            print(f"[{s['id']}] ABORT: {len(hits)} matches, expected {s['expect_matches']}")
            return 3
        off = hits[0]
        edits = []
        for k, t in enumerate(ht):
            if t == "??":
                continue
            new = int(t, 16)
            if orig[off + k] != new:
                edits.append((off + k, orig[off + k], new))
            if pt[k] == "??":
                print(f"[{s['id']}] ABORT: patch byte {k} lies on a wildcard of the pattern")
                return 3
            if off + k in claimed:
                print(f"[{s['id']}] ABORT: byte {off + k:#x} also patched by {claimed[off + k]}")
                return 3
            claimed[off + k] = s["id"]
        plan.append((s, off, edits))

    for s, off, edits in plan:
        for o, _old, new in edits:
            buf[o] = new

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(bytes(buf))
    newsha = hashlib.sha256(bytes(buf)).hexdigest().upper()
    changed = sum(1 for x, y in zip(orig, buf) if x != y)
    print(f"wrote {out}\npatched sha256 {newsha}\n{changed} bytes differ from the input\n")

    for s, off, edits in plan:
        rva = pe.off2rva(off)
        print("=" * 100)
        print(f"{s['id']}  [{s['feature']}, status {s['status']}]  match at file {off:#x} / RVA {rva:#x}, {len(tokens(s['pattern']))} bytes")
        print(f"  {s['description']}")
        for o, old, new in edits:
            print(f"  byte file {o:#x} (RVA {pe.off2rva(o):#x}): {old:02x} -> {new:02x}")
        mark = {o for o, _, _ in edits}
        for label, data in (("BEFORE", orig), ("AFTER ", bytes(buf))):
            print(f"  --- {label}")
            lines = disasm_lines(pe, data, off, len(tokens(s["pattern"])), mark)
            idx = [i for i, (io, txt) in enumerate(lines) if txt.startswith("=>")]
            if not idx:
                idx = [0]
            keep = set()
            for i in idx:
                keep.update(range(max(0, i - a.context), min(len(lines), i + a.context + 1)))
            prev = None
            for i in sorted(keep):
                if prev is not None and i != prev + 1:
                    print("      ...")
                print("    " + lines[i][1])
                prev = i
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
