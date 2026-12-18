import json
from pathlib import Path

import pytest

import make_fake_install as mfi
from stereopatch import discovery
from stereopatch.signatures import Signature, find_matches


def test_planted_patterns_match_exactly_where_planted():
    data, offsets = mfi.make_module_bytes(size=500_000, seed=5)
    for d in mfi.default_signature_dicts():
        assert find_matches(data, d["pattern"]) == offsets[d["id"]]


def test_deterministic_and_copies():
    a = mfi.make_module_bytes(size=300_000, seed=9)
    assert a == mfi.make_module_bytes(size=300_000, seed=9)
    data, offs = mfi.make_module_bytes(size=300_000, seed=9, copies={"test-gain": 3, "test-stereo": 0})
    d = {x["id"]: x for x in mfi.default_signature_dicts()}
    assert len(offs["test-gain"]) == 3 and offs["test-stereo"] == []
    assert find_matches(data, d["test-gain"]["pattern"]) == offs["test-gain"]
    assert find_matches(data, d["test-stereo"]["pattern"]) == []


def test_tree_layout_is_discoverable(tmp_path):
    fake = mfi.build_fake_install(tmp_path, channel="Canary", app_version="1.0.42", module_n=4)
    [inst] = discovery.find_installs(tmp_path)
    assert (inst.channel, inst.app_version) == ("Canary", "1.0.42")
    assert inst.voice_node == fake.voice_node and inst.voice_node.is_file()
    assert "discord_voice-4" in str(inst.module_dir)


def test_signature_dicts_are_valid():
    for d in mfi.default_signature_dicts():
        Signature.from_dict(d)


def test_refuses_to_build_in_a_protected_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(mfi, "_protected_dirs", lambda: [tmp_path.resolve()])
    with pytest.raises(RuntimeError, match="refusing"):
        mfi.build_fake_install(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_real_local_app_data_is_in_the_protected_list():
    # only inspects the list; never builds anything under the real directory
    assert (Path.home() / "AppData" / "Local").resolve() in mfi._protected_dirs()


def test_cli_main(tmp_path, capsys):
    assert mfi.main([str(tmp_path / "out"), "--size", "200000"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert Path(info["voice_node"]).is_file()
    assert len(list(Path(info["signatures_dir"]).glob("*.json"))) == 4
