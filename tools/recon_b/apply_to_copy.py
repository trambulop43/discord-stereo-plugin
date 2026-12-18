"""Apply RECON-B signatures (bitrate-*, gain-*) to a COPY of the module and show before/after disassembly.

usage: python -I tools/recon_b/apply_to_copy.py <discord_voice.node.orig> [--out recon_work/discord_voice.node.patched]
                                                  [--sigdir src/stereopatch/signatures] [--only id1,id2]

Never touches the live Discord install.  The copy and the report are written under recon_work/ (gitignored).
Exit code 0 only if every signature matched exactly once and the patched copy re-matches the patched pattern once.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from recon_b.pelib import PE, disasm
from recon_b.sigspec import apply_patch_bytes, find_matches, patched_pattern

ROOT = HERE.parents[1]


def listing(pe: PE, data: bytes, off: int, n: int, changed: set[int], win: int | None = None) -> list[str]:
    rva = pe.off2rva(off)
    import capstone
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.skipdata = True
    out = []
    for ins in md.disasm(data[off:off + n], pe.image_base + rva):
        r = ins.address - pe.image_base
        o = pe.rva2off(r)
        if win is not None and ins.mnemonic == ".byte" and o >= off + win:
            break   # truncated trailing instruction of the display-only context
        hit = any(o + i in changed for i in range(ins.size))
        out.append(f"  {'*' if hit else ' '} {r:08x} [{o:08x}] {ins.bytes.hex(' '):<28} {ins.mnemonic} {ins.op_str}")
        if win is not None and o + ins.size >= off + win and ins.mnemonic in ("ret", "int3"):
            break   # display-only context stops at the end of the function
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("node")
    ap.add_argument("--out", default=str(ROOT / "recon_work" / "discord_voice.node.patched"))
    ap.add_argument("--sigdir", default=str(ROOT / "src" / "stereopatch" / "signatures"))
    ap.add_argument("--only", default="")
    a = ap.parse_args()

    node = Path(a.node)
    out = Path(a.out)
    live = Path.home() / "AppData" / "Local" / "Discord"
    assert live not in out.resolve().parents and live not in node.resolve().parents, "refusing to touch live Discord"
    out.parent.mkdir(parents=True, exist_ok=True)

    pe = PE(node)
    orig = pe.data
    buf = bytearray(orig)
    only = {s for s in a.only.split(",") if s}
    sigs = []
    for p in sorted(Path(a.sigdir).glob("*.json")):
        j = json.loads(p.read_text(encoding="utf-8"))
        if not (j["id"].startswith("bitrate-") or j["id"].startswith("gain-")):
            continue
        if only and j["id"] not in only:
            continue
        sigs.append(j)
    print(f"original sha256 {hashlib.sha256(orig).hexdigest().upper()} ({len(orig)} bytes)")
    rc = 0
    changed_all: set[int] = set()
    report = []
    for j in sigs:
        pat, pch = j["pattern"], j["patch"]
        n = len(pat.split())
        offs = find_matches(orig, pat)
        if len(offs) != j["expect_matches"]:
            print(f"[FAIL] {j['id']}: {len(offs)} matches (expected {j['expect_matches']})")
            rc = 1
            continue
        o = offs[0]
        new = apply_patch_bytes(orig[o:o + n], pch)
        changed = {o + i for i in range(n) if new[i] != orig[o + i]}
        buf[o:o + n] = new
        changed_all |= changed
        hdr = (f"\n=== {j['id']}  (feature {j['feature']}, status {j['status']})\n"
               f"    match at file offset {o:#x} (RVA {pe.off2rva(o):#x}), {n} bytes, {len(changed)} bytes changed")
        ctx = 0x30   # display-only: show the instructions that follow the matched window too
        before = listing(pe, orig, o, n + ctx, changed, n)
        after = listing(pe, bytes(buf), o, n + ctx, changed, n)
        report += [hdr, "  -- BEFORE", *before, "  -- AFTER (changed instructions marked *)", *after]

    patched = bytes(buf)
    # idempotency / uniqueness on the patched copy
    for j in sigs:
        pp = patched_pattern(j["pattern"], j["patch"])
        m_new = find_matches(patched, pp)
        m_old = find_matches(patched, j["pattern"])
        line = f"[{'ok' if len(m_new) == 1 and not m_old else 'FAIL'}] {j['id']}: patched-pattern matches={len(m_new)}, original-pattern matches={len(m_old)}"
        report.append(line)
        if not (len(m_new) == 1 and not m_old):
            rc = 1
    diff = [i for i in range(len(orig)) if orig[i] != patched[i]] if changed_all else []
    assert set(diff) == changed_all, "unexpected bytes changed outside signature regions"
    out.write_bytes(patched)
    report.append(f"\npatched copy: {out}  sha256 {hashlib.sha256(patched).hexdigest().upper()}  "
                  f"({len(diff)} bytes differ from original, all inside declared signature regions)")
    text = "\n".join(report)
    print(text)
    (out.parent / "apply_report.txt").write_text(text + "\n", encoding="utf-8")
    return rc


if __name__ == "__main__":
    sys.exit(main())
