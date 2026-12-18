"""Backup cleanup on uninstall: purge never removes the only copy of the original."""
from __future__ import annotations

from pathlib import Path

import pytest

from stereopatch import engine
from stereopatch.discovery import Install
from stereopatch.signatures import Signature


def make_install(tmp_path: Path) -> tuple[Install, bytes]:
    mod = tmp_path / "Discord" / "app-1.0.0" / "modules" / "discord_voice-1" / "discord_voice"
    mod.mkdir(parents=True)
    node = mod / "discord_voice.node"
    original = b"\x00" * 16 + bytes.fromhex("AABBCC00") + b"\x00" * 16
    node.write_bytes(original)
    return Install("Stable", tmp_path / "Discord", "1.0.0", mod, node), original


SIGS = [Signature.from_dict({"id": "s1", "feature": "stereo",
                             "pattern": "AA BB CC ??", "patch": "?? ?? 02 ??"})]


def test_purge_refuses_while_patched_and_keeps_backup(tmp_path):
    inst, _ = make_install(tmp_path)
    engine.apply(inst, SIGS)
    assert engine.backup_path(inst).is_file()
    with pytest.raises(ValueError, match="patched"):
        engine.purge(inst)
    assert engine.backup_path(inst).is_file()          # still there
    assert engine.restore(inst)                         # and still usable


def test_purge_after_restore_removes_only_our_files(tmp_path):
    inst, original = make_install(tmp_path)
    engine.apply(inst, SIGS)
    assert engine.restore(inst)
    removed = engine.purge(inst)
    assert engine.backup_path(inst) in removed
    assert not engine.backup_path(inst).exists()
    assert not engine.manifest_path(inst).exists()
    assert not engine.state_path(inst).exists()
    assert inst.voice_node.read_bytes() == original     # module itself untouched
    other = inst.module_dir / "index.js"                # unrelated files survive
    other.write_text("x")
    engine.purge(inst)
    assert other.read_text() == "x"


def test_purge_on_never_patched_install_is_a_noop(tmp_path):
    inst, original = make_install(tmp_path)
    assert engine.purge(inst) == []
    assert inst.voice_node.read_bytes() == original


def test_purge_is_idempotent(tmp_path):
    inst, _ = make_install(tmp_path)
    engine.apply(inst, SIGS)
    engine.restore(inst)
    engine.purge(inst)
    assert engine.purge(inst) == []
