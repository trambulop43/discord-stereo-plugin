"""Generate src/stereopatch/signatures/{bitrate,gain}-*.json from tools/recon_b/specs.py and PROVE uniqueness.

usage: python -I tools/recon_b/make_signatures.py <discord_voice.node.orig> [outdir]
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from recon_b.pelib import PE
from recon_b.sigspec import build, find_matches, apply_patch_bytes, patched_pattern, write_json
from recon_b.specs import SPECS

def main() -> int:
    node = Path(sys.argv[1])
    outdir = Path(sys.argv[2]) if len(sys.argv) > 2 else HERE.parents[1] / "src" / "stereopatch" / "signatures"
    outdir.mkdir(parents=True, exist_ok=True)
    pe = PE(node)
    data = pe.data
    bad = 0
    regions = []
    for spec in SPECS:
        sig = build(pe, spec)
        offs = find_matches(data, sig["pattern"])
        ok = offs == [pe.rva2off(spec.start)]
        n_fixed = sum(1 for t in sig["pattern"].split() if t != "??")
        print(f"{sig['id']:30} len={len(sig['pattern'].split()):3} fixed={n_fixed:3} matches={len(offs)} "
              f"at {[hex(o) for o in offs]} expected {pe.rva2off(spec.start):#x} -> {'OK' if ok else 'FAIL'}")
        if not ok:
            bad += 1
            continue
        # patched image must match the patched pattern exactly once and the original pattern zero times
        o = offs[0]
        n = len(sig["pattern"].split())
        patched = bytearray(data)
        patched[o:o + n] = apply_patch_bytes(data[o:o + n], sig["patch"])
        pp = patched_pattern(sig["pattern"], sig["patch"])
        m1 = find_matches(bytes(patched), pp)
        m0 = find_matches(bytes(patched), sig["pattern"])
        print(f"{'':30} patched-pattern matches={len(m1)} original-pattern in patched={len(m0)}")
        if m1 != [o] or m0:
            bad += 1
            continue
        write_json(sig, outdir)
        for e in spec.edits:
            regions.append((spec.id, e.rva, len(e.expect) // 2))
    print("\nedited byte ranges (RVA / file offset):")
    for sid, rva, n in regions:
        print(f"  {sid:30} {rva:#09x}-{rva+n:#09x}  off {pe.rva2off(rva):#09x}")
    return 1 if bad else 0

sys.exit(main())
