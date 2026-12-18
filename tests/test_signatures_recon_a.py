"""Tests for the recon-A signatures (stereo-* and highpass-*).

Static checks always run. Binary checks run only when STEREOPATCH_TEST_NODE points at the
original 1.0.9274 discord_voice.node (SHA-256 2051E349...); otherwise they are skipped.
The matcher below is deliberately tiny and independent of the core engine.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

import pytest

SIG_DIR = Path(__file__).resolve().parents[1] / "src" / "stereopatch" / "signatures"
EXPECTED_SHA = "2051E34987BD16A1C937A0F100EB4E4FD81BC13721B94894C3B5714EFCDD95B7"
BUILD = "1.0.9274"
FEATURES = {"stereo", "highpass"}
HEX = re.compile(r"^(?:[0-9A-Fa-f]{2}|\?\?)$")
REQUIRED = {
    "id": str, "description": str, "feature": str, "builds": list, "module_sha256": list,
    "status": str, "pattern": str, "patch": str, "expect_matches": int, "notes": str,
}


def _load() -> list[dict]:
    out = []
    for f in sorted(SIG_DIR.glob("*.json")):
        j = json.loads(f.read_text(encoding="utf-8"))
        j["_file"] = f.name
        if str(j.get("id", "")).startswith(("stereo-", "highpass-")):
            out.append(j)
    return out


SIGS = _load()
IDS = [s["id"] for s in SIGS]


def _toks(s: str) -> list[str]:
    return s.split()


def _regex(tokens: list[str]) -> re.Pattern[bytes]:
    return re.compile(b"".join(b"." if t == "??" else re.escape(bytes([int(t, 16)])) for t in tokens), re.S)


def _find(data: bytes | bytearray, tokens: list[str]) -> list[int]:
    rx, pos, out = _regex(tokens), 0, []
    while (m := rx.search(data, pos)):
        out.append(m.start())
        pos = m.start() + 1
    return out


def test_signatures_present():
    assert len(SIGS) >= 1
    feats = {s["feature"] for s in SIGS}
    assert feats <= FEATURES
    # recon A is expected to deliver both features
    assert "stereo" in feats and "highpass" in feats


@pytest.mark.parametrize("sig", SIGS, ids=IDS)
def test_schema(sig: dict):
    for k, t in REQUIRED.items():
        assert k in sig, f"missing {k}"
        assert isinstance(sig[k], t), f"{k} has wrong type"
    assert sig["_file"] == sig["id"] + ".json"
    assert sig["feature"] in FEATURES
    assert sig["id"].startswith(sig["feature"] + "-")
    assert re.fullmatch(r"[a-z0-9][a-z0-9-]*", sig["id"])
    assert BUILD in sig["builds"]
    assert EXPECTED_SHA in [h.upper() for h in sig["module_sha256"]]
    assert sig["status"] in {"unverified", "verified"}
    assert sig["status"] == "unverified", "only a human may promote a signature to verified"
    assert sig["expect_matches"] == 1
    assert len(sig["notes"]) > 200, "notes must explain evidence and confidence"
    assert re.search(r"confidence", sig["notes"], re.I)


@pytest.mark.parametrize("sig", SIGS, ids=IDS)
def test_pattern_and_patch_shape(sig: dict):
    pt, ht = _toks(sig["pattern"]), _toks(sig["patch"])
    assert all(HEX.match(t) for t in pt), "bad pattern token"
    assert all(HEX.match(t) for t in ht), "bad patch token"
    assert len(pt) == len(ht), "patch must be exactly as long as the pattern"
    assert len(pt) >= 16, "pattern too short to be specific"
    assert sum(t != "??" for t in pt) >= 12, "too few literal bytes"
    changed = [i for i, t in enumerate(ht) if t != "??"]
    assert changed, "patch changes nothing"
    for i in changed:
        assert pt[i] != "??", f"patch byte {i} sits on a pattern wildcard (original unknown)"
        assert pt[i].upper() != ht[i].upper(), f"patch byte {i} equals the original byte"
    # keep the edit tiny: a patch is a handful of bytes, never a rewrite of the pattern
    assert len(changed) <= 8
    # first/last token must be literal so the match is anchored
    assert pt[0] != "??" and pt[-1] != "??"


def test_ids_unique():
    assert len(IDS) == len(set(IDS))


# ---------------------------------------------------------------- binary checks
NODE = os.environ.get("STEREOPATCH_TEST_NODE")
needs_node = pytest.mark.skipif(not NODE or not Path(NODE).is_file(),
                                reason="STEREOPATCH_TEST_NODE not set / not a file")


@pytest.fixture(scope="module")
def data() -> bytes:
    assert NODE
    d = Path(NODE).read_bytes()
    assert hashlib.sha256(d).hexdigest().upper() == EXPECTED_SHA, "wrong module build for these signatures"
    return d


@needs_node
@pytest.mark.parametrize("sig", SIGS, ids=IDS)
def test_matches_exactly_once(sig: dict, data: bytes):
    assert len(_find(data, _toks(sig["pattern"]))) == sig["expect_matches"]


@needs_node
def test_patch_regions_disjoint_and_idempotent(data: bytes):
    buf = bytearray(data)
    claimed: dict[int, str] = {}
    placed = []
    for s in SIGS:
        pt, ht = _toks(s["pattern"]), _toks(s["patch"])
        (off,) = _find(data, pt)
        patched_tokens = [h if h != "??" else p for p, h in zip(pt, ht)]
        for i, h in enumerate(ht):
            if h == "??":
                continue
            assert off + i not in claimed, f"{s['id']} overlaps {claimed[off + i]}"
            claimed[off + i] = s["id"]
            buf[off + i] = int(h, 16)
        placed.append((s, pt, patched_tokens))
    for s, pt, patched_tokens in placed:
        # after patching: the original pattern is gone, the patched form matches once (=> 'already')
        assert _find(buf, pt) == [], f"{s['id']}: original pattern still matches after patching"
        assert len(_find(buf, patched_tokens)) == 1, f"{s['id']}: patched form not found exactly once"


@needs_node
def test_patched_bytes_decode_sanely(data: bytes):
    """Patched sites must still decode to whole instructions (needs capstone; skip otherwise)."""
    cap = pytest.importorskip("capstone")
    cs = cap.Cs(cap.CS_ARCH_X86, cap.CS_MODE_64)
    for s in SIGS:
        pt, ht = _toks(s["pattern"]), _toks(s["patch"])
        (off,) = _find(data, pt)
        patched = bytes(int(h, 16) if h != "??" else data[off + i] for i, h in enumerate(ht))
        first = next(i for i, h in enumerate(ht) if h != "??")
        last = max(i for i, h in enumerate(ht) if h != "??")
        # decode from the pattern start; every instruction touching the patched bytes must be valid
        pos, ok = 0, False
        while pos <= last:
            ins = list(cs.disasm(patched[pos:pos + 15], 0, 1))
            assert ins, f"{s['id']}: undecodable bytes at +{pos:#x} after patching"
            pos += ins[0].size
            if pos > first:
                ok = True
        assert ok
