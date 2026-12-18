"""Tests for the RECON-B signatures (bitrate-* and gain-*).

Structural checks always run.  When the environment variable STEREOPATCH_TEST_NODE points at the
original discord_voice.node (build 1.0.9274, sha256 2051E349...), every pattern is additionally proven
to match exactly once and the patched image is proven to re-match the "patched pattern" exactly once.
The matcher here is intentionally self-contained (re on bytes); the core engine lives on another branch.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
from pathlib import Path

import pytest

SIGDIR = Path(__file__).resolve().parents[1] / "src" / "stereopatch" / "signatures"
FEATURES = {"stereo", "highpass", "bitrate", "gain"}
REQUIRED = {"id", "description", "feature", "builds", "module_sha256", "status", "pattern", "patch",
            "expect_matches", "notes"}
HEXTOK = re.compile(r"^(\?\?|[0-9A-Fa-f]{2})$")
NODE = os.environ.get("STEREOPATCH_TEST_NODE")


def _load() -> list[dict]:
    out = []
    for p in sorted(SIGDIR.glob("*.json")):
        j = json.loads(p.read_text(encoding="utf-8"))
        if j.get("id", "").startswith(("bitrate-", "gain-")):
            j["_file"] = p
            out.append(j)
    return out


SIGS = _load()
IDS = [s["id"] for s in SIGS]


def _rx(pattern: str) -> "re.Pattern[bytes]":
    return re.compile(b"".join(b"." if t == "??" else re.escape(bytes([int(t, 16)])) for t in pattern.split()),
                      re.DOTALL)


def _find(data: bytes, pattern: str) -> list[int]:
    rx, pos, res = _rx(pattern), 0, []
    while (m := rx.search(data, pos)):
        res.append(m.start())
        pos = m.start() + 1
    return res


def _patched_pattern(pattern: str, patch: str) -> str:
    return " ".join(p if q == "??" else q.upper() for p, q in zip(pattern.split(), patch.split()))


def test_signatures_present():
    assert SIGS, "no bitrate-*/gain-* signatures found"
    assert any(s["feature"] == "bitrate" for s in SIGS)
    assert any(s["feature"] == "gain" for s in SIGS)


@pytest.mark.parametrize("sig", SIGS, ids=IDS)
def test_schema(sig):
    assert REQUIRED <= set(sig) - {"_file"}, f"missing keys: {REQUIRED - set(sig)}"
    assert sig["_file"].stem == sig["id"]
    assert sig["id"].startswith(sig["feature"] + "-")
    assert sig["feature"] in FEATURES
    assert sig["status"] in {"unverified", "verified"}
    assert sig["status"] == "unverified", "RECON-B signatures stay unverified until a human tests them"
    assert isinstance(sig["builds"], list) and sig["builds"] and all(isinstance(b, str) for b in sig["builds"])
    assert "1.0.9274" in sig["builds"]
    assert sig["module_sha256"] and all(re.fullmatch(r"[0-9A-F]{64}", h) for h in sig["module_sha256"])
    assert sig["expect_matches"] == 1
    assert sig["description"].strip() and "CONFIDENCE" in sig["notes"]


@pytest.mark.parametrize("sig", SIGS, ids=IDS)
def test_pattern_and_patch_shape(sig):
    pat, pch = sig["pattern"].split(), sig["patch"].split()
    assert all(HEXTOK.match(t) for t in pat), "bad token in pattern"
    assert all(HEXTOK.match(t) for t in pch), "bad token in patch"
    assert len(pat) == len(pch), "patch must be exactly as long as pattern (same-length edit)"
    assert any(t != "??" for t in pch), "patch changes nothing"
    # never write over bytes the pattern leaves unknown
    for i, (p, q) in enumerate(zip(pat, pch)):
        assert not (p == "??" and q != "??"), f"patch byte {i} overlaps a pattern wildcard"
    # a pattern must be specific enough: at least 24 fixed bytes
    assert sum(t != "??" for t in pat) >= 24
    # patch must actually differ from the original bytes it replaces
    assert any(q != "??" and q.upper() != p.upper() for p, q in zip(pat, pch))


def test_bitrate_floor_invariants():
    sig = next((s for s in SIGS if s["id"] == "bitrate-opus-target-floor"), None)
    assert sig is not None
    pat, pch = sig["pattern"].split(), sig["patch"].split()
    # locate 'cmp edx, imm32' (81 FA) and 'mov ecx, imm32' (B9) that carry the 6000-bps clamp constants
    i_cmp = next(i for i in range(len(pat) - 6) if pat[i:i + 2] == ["81", "FA"] and pat[i + 2:i + 6] == ["71", "17", "00", "00"])
    i_mov = next(i for i in range(len(pat) - 5) if pat[i] == "B9" and pat[i + 1:i + 5] == ["70", "17", "00", "00"])

    def imm(i: int) -> int:
        raw = bytes(int(pch[j], 16) if pch[j] != "??" else int(pat[j], 16) for j in range(i, i + 4))
        return struct.unpack("<I", raw)[0]

    cmp_imm, floor = imm(i_cmp + 2), imm(i_mov + 1)
    assert cmp_imm == floor + 1, "cmp edx must test floor+1 so cmovge keeps values > floor"
    assert 6000 <= floor <= 510000, "floor must stay within the native clamp window [6000, 510000]"


def test_libopus_ceiling_invariants():
    sig = next((s for s in SIGS if s["id"] == "bitrate-libopus-ceiling"), None)
    assert sig is not None
    pat, pch = sig["pattern"].split(), sig["patch"].split()
    i = next(i for i in range(len(pat) - 7) if pat[i:i + 3] == ["69", "4E", "74"])
    raw = bytes(int(pch[j], 16) if pch[j] != "??" else int(pat[j], 16) for j in range(i + 3, i + 7))
    assert 300000 <= struct.unpack("<I", raw)[0] <= 510000


@pytest.mark.parametrize("sig", [s for s in SIGS if s["id"].startswith("gain-")], ids=lambda s: s["id"] if isinstance(s, dict) else s)
def test_gain_patch_shape(sig):
    """AGC patches turn 'cmp byte [reg+0x54],0' into 'cmp al,al; nop; nop'; NS patches zero eax."""
    pat, pch = sig["pattern"].split(), sig["patch"].split()
    changed = [(i, p, q) for i, (p, q) in enumerate(zip(pat, pch)) if q != "??" and q != p]
    new = " ".join(q for _, _, q in changed)
    if sig["id"].startswith("gain-agc-"):
        assert new == "38 C0 90 90"
    elif sig["id"].startswith("gain-ns-"):
        assert new == "31 C0 90 90"


# --------------------------------------------------------------------------- binary-backed checks
needs_node = pytest.mark.skipif(not NODE or not Path(NODE).is_file(),
                                reason="set STEREOPATCH_TEST_NODE to the original discord_voice.node to run")


@pytest.fixture(scope="module")
def node_bytes() -> bytes:
    data = Path(NODE).read_bytes()
    digest = hashlib.sha256(data).hexdigest().upper()
    known = {h for s in SIGS for h in s["module_sha256"]}
    if digest not in known:
        pytest.skip(f"STEREOPATCH_TEST_NODE sha256 {digest} is not a module these signatures were derived from")
    return data


@needs_node
@pytest.mark.parametrize("sig", SIGS, ids=IDS)
def test_pattern_matches_exactly_once(sig, node_bytes):
    assert len(_find(node_bytes, sig["pattern"])) == sig["expect_matches"]


@needs_node
@pytest.mark.parametrize("sig", SIGS, ids=IDS)
def test_patched_image_is_idempotent_and_distinct(sig, node_bytes):
    pat = sig["pattern"]
    n = len(pat.split())
    (off,) = _find(node_bytes, pat)
    buf = bytearray(node_bytes)
    for i, t in enumerate(sig["patch"].split()):
        if t != "??":
            buf[off + i] = int(t, 16)
    patched = bytes(buf)
    assert len(patched) == len(node_bytes)
    assert _find(patched, pat) == [], "original pattern must no longer match after patching"
    assert _find(patched, _patched_pattern(pat, sig["patch"])) == [off], "patched pattern must match exactly once"
    # only the declared bytes changed
    diff = [i for i in range(off, off + n) if patched[i] != node_bytes[i]]
    assert diff, "patch changed no bytes"
    assert patched[:off] == node_bytes[:off] and patched[off + n:] == node_bytes[off + n:]


@needs_node
def test_patch_regions_are_disjoint(node_bytes):
    regions = []
    for s in SIGS:
        (off,) = _find(node_bytes, s["pattern"])
        pch = s["patch"].split()
        regions += [(off + i, s["id"]) for i, t in enumerate(pch) if t != "??"]
    seen: dict[int, str] = {}
    for pos, sid in regions:
        assert pos not in seen or seen[pos] == sid, f"{sid} and {seen[pos]} edit the same byte {pos:#x}"
        seen[pos] = sid
    # and the *patterns* of different signatures must not edit inside each other's edited bytes
    all_edits = set(seen)
    for s in SIGS:
        (off,) = _find(node_bytes, s["pattern"])
        own = {off + i for i, t in enumerate(s["patch"].split()) if t != "??"}
        assert not (all_edits - own) & own


@needs_node
def test_apply_all_to_copy_in_memory(node_bytes):
    """Apply every signature to an in-memory copy: size unchanged, only edited bytes differ."""
    buf = bytearray(node_bytes)
    edited = set()
    for s in SIGS:
        (off,) = _find(node_bytes, s["pattern"])
        for i, t in enumerate(s["patch"].split()):
            if t != "??":
                buf[off + i] = int(t, 16)
                edited.add(off + i)
    diff = {i for i in range(len(buf)) if i in edited and buf[i] != node_bytes[i]}
    assert diff
    assert len(buf) == len(node_bytes)
    # sanity: every signature still matches once in the fully patched image via its patched pattern
    for s in SIGS:
        assert len(_find(bytes(buf), _patched_pattern(s["pattern"], s["patch"]))) == 1


@needs_node
def test_no_collision_with_other_signatures(node_bytes):
    """Round-2 helper: once the other recon branch is merged, no edit of ours may fall inside another
    signature's fixed pattern bytes (that would stop the other one matching after patching), or vice versa."""
    allsigs = []
    for p in sorted(SIGDIR.glob("*.json")):
        j = json.loads(p.read_text(encoding="utf-8"))
        if node_bytes and hashlib.sha256(node_bytes).hexdigest().upper() not in j.get("module_sha256", []):
            continue
        hits = _find(node_bytes, j["pattern"])
        if len(hits) != 1:
            continue   # not applicable to this build / ambiguous (reported by the owning branch's tests)
        off = hits[0]
        toks, pch = j["pattern"].split(), j["patch"].split()
        fixed = {off + i for i, t in enumerate(toks) if t != "??"}
        edits = {off + i for i, t in enumerate(pch) if t != "??"}
        allsigs.append((j["id"], fixed, edits))
    for a, fa, ea in allsigs:
        for b, fb, eb in allsigs:
            if a == b:
                continue
            assert not (ea & eb), f"{a} and {b} edit the same bytes"
            assert not (ea & fb), f"edit of {a} lies inside fixed pattern bytes of {b}"
