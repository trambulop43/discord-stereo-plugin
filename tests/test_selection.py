"""Default / opt-in signature selection and --only (round-2 integration feature)."""
from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from stereopatch import app, engine, signatures
from stereopatch.discovery import Install
from stereopatch.signatures import Signature, SignatureError


def sig(sid: str, feature: str, pattern: str, patch: str, **kw) -> Signature:
    return Signature.from_dict({"id": sid, "feature": feature, "pattern": pattern,
                                "patch": patch, **kw})


@pytest.fixture
def sigs() -> list[Signature]:
    return [
        sig("stereo-a", "stereo", "AA BB CC ??", "?? ?? 02 ??"),
        sig("gain-agc", "gain", "11 22 33 ??", "?? ?? 00 ??"),
        sig("gain-ns", "gain", "44 55 66 ??", "?? ?? 00 ??", default=False),
        sig("bitrate-floor", "bitrate", "77 88 99 ??", "?? ?? 01 ??", default=False),
    ]


def ids(selected) -> list[str]:
    return [s.id for s in selected]


def test_default_flag_parsing_and_validation():
    assert sig("x", "stereo", "01 ??", "?? 02").default is True
    assert sig("x", "stereo", "01 ??", "?? 02", default=False).default is False
    with pytest.raises(SignatureError):
        sig("x", "stereo", "01 ??", "?? 02", default="no")


def test_no_filter_selects_only_default_signatures(sigs):
    assert ids(engine.select_signatures(sigs)) == ["stereo-a", "gain-agc"]


def test_explicit_feature_includes_optional_signatures_of_that_feature(sigs):
    assert ids(engine.select_signatures(sigs, {"gain"})) == ["gain-agc", "gain-ns"]
    assert ids(engine.select_signatures(sigs, {"bitrate"})) == ["bitrate-floor"]


def test_only_wins_over_features(sigs):
    only = engine.normalize_only("gain-ns, stereo-a", sigs)
    assert ids(engine.select_signatures(sigs, {"bitrate"}, only)) == ["stereo-a", "gain-ns"] or \
        sorted(ids(engine.select_signatures(sigs, {"bitrate"}, only))) == ["gain-ns", "stereo-a"]


def test_only_rejects_unknown_ids_and_empty_means_no_restriction(sigs):
    with pytest.raises(ValueError, match="nope"):
        engine.normalize_only(["stereo-a", "nope"], sigs)
    assert engine.normalize_only(None, sigs) is None
    assert engine.normalize_only(" , ", sigs) is None


def test_skip_reason_texts(sigs):
    assert "optional" in engine.skip_reason(sigs[2], None, None)
    assert "not selected" in engine.skip_reason(sigs[0], {"gain"}, None)
    assert "--only" in engine.skip_reason(sigs[0], None, {"gain-agc"})


# --- real apply on synthetic bytes -----------------------------------------
def make_install(tmp_path: Path) -> Install:
    mod = tmp_path / "Discord" / "app-1.0.0" / "modules" / "discord_voice-1" / "discord_voice"
    mod.mkdir(parents=True)
    node = mod / "discord_voice.node"
    node.write_bytes(b"\x00" * 16 + bytes.fromhex("AABBCC00") + b"\x90" * 8
                     + bytes.fromhex("11223300") + b"\x90" * 8 + bytes.fromhex("44556600")
                     + b"\x90" * 8 + bytes.fromhex("77889900") + b"\x00" * 16)
    return Install("Stable", tmp_path / "Discord", "1.0.0", mod, node)


def results(report) -> dict[str, str]:
    return {r.sig_id: r.status for r in report.results}


def test_apply_default_set_leaves_optional_signatures_untouched(tmp_path, sigs):
    inst = make_install(tmp_path)
    report = engine.apply(inst, sigs)
    assert results(report) == {"stereo-a": "applied", "gain-agc": "applied",
                               "gain-ns": "skipped", "bitrate-floor": "skipped"}
    data = inst.voice_node.read_bytes()
    assert bytes.fromhex("44556600") in data and bytes.fromhex("77889900") in data
    assert bytes.fromhex("AABB0200") in data


def test_apply_only_bisects_a_single_signature(tmp_path, sigs):
    inst = make_install(tmp_path)
    report = engine.apply(inst, sigs, only="bitrate-floor")
    assert results(report) == {"stereo-a": "skipped", "gain-agc": "skipped",
                               "gain-ns": "skipped", "bitrate-floor": "applied"}
    assert bytes.fromhex("AABBCC00") in inst.voice_node.read_bytes()  # stereo untouched


def test_apply_unknown_only_id_raises_before_writing(tmp_path, sigs):
    inst = make_install(tmp_path)
    before = inst.voice_node.read_bytes()
    with pytest.raises(ValueError):
        engine.apply(inst, sigs, only="does-not-exist")
    assert inst.voice_node.read_bytes() == before


# --- license gate is asked only about selected features --------------------
def test_run_patch_gates_only_selected_features(tmp_path, sigs, monkeypatch):
    asked: list[str | None] = []
    fake = types.ModuleType("stereopatch.gate")
    fake.require_license = lambda feature=None: asked.append(feature)
    monkeypatch.setitem(sys.modules, "stereopatch.gate", fake)
    monkeypatch.setattr(signatures, "load_signatures", lambda *a, **k: sigs)
    inst = make_install(tmp_path)

    app.run_patch(inst, dry_run=True)                    # default set: stereo + gain
    assert sorted(f for f in asked if f) == ["gain", "stereo"]

    asked.clear()
    app.run_patch(inst, dry_run=True, only="bitrate-floor")
    assert [f for f in asked if f] == ["bitrate"]
