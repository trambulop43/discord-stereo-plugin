from pathlib import Path

from stereopatch.discovery import Install, find_installs


def make(lad: Path, root: str, version: str, module_n: int = 1, node: bool = True) -> Path:
    module_dir = lad / root / f"app-{version}" / "modules" / f"discord_voice-{module_n}" / "discord_voice"
    module_dir.mkdir(parents=True)
    if node:
        (module_dir / "discord_voice.node").write_bytes(b"x")
    return module_dir


def test_finds_stable(tmp_path):
    md = make(tmp_path, "Discord", "1.0.9274")
    [inst] = find_installs(tmp_path)
    assert isinstance(inst, Install)
    assert inst.channel == "Stable"
    assert inst.root == tmp_path / "Discord"
    assert inst.app_version == "1.0.9274"
    assert inst.module_dir == md
    assert inst.voice_node == md / "discord_voice.node"


def test_all_channels_in_order(tmp_path):
    make(tmp_path, "DiscordCanary", "1.0.600")
    make(tmp_path, "DiscordPTB", "1.0.1100")
    make(tmp_path, "Discord", "1.0.9274")
    assert [(i.channel, i.app_version) for i in find_installs(tmp_path)] == [
        ("Stable", "1.0.9274"), ("PTB", "1.0.1100"), ("Canary", "1.0.600")]


def test_highest_app_version_wins_numerically(tmp_path):
    make(tmp_path, "Discord", "1.0.9100")
    make(tmp_path, "Discord", "1.0.9274")
    make(tmp_path, "Discord", "1.0.10001")   # lexicographically smaller than 9274
    [inst] = find_installs(tmp_path)
    assert inst.app_version == "1.0.10001"


def test_newest_app_without_voice_module_falls_back(tmp_path):
    make(tmp_path, "Discord", "1.0.9274")
    (tmp_path / "Discord" / "app-1.0.9300").mkdir()          # mid-update: no modules yet
    make(tmp_path, "Discord", "1.0.9301", node=False)         # module dir exists, node missing
    [inst] = find_installs(tmp_path)
    assert inst.app_version == "1.0.9274"


def test_highest_module_number_wins(tmp_path):
    make(tmp_path, "Discord", "1.0.9274", module_n=1)
    md = make(tmp_path, "Discord", "1.0.9274", module_n=3)
    make(tmp_path, "Discord", "1.0.9274", module_n=2)
    [inst] = find_installs(tmp_path)
    assert inst.module_dir == md


def test_ignores_unrelated_folders(tmp_path):
    make(tmp_path, "DiscordDevelopment", "1.0.1")
    make(tmp_path, "Discord_old", "1.0.1")
    (tmp_path / "Discord" / "app-notaversion" / "modules").mkdir(parents=True)
    (tmp_path / "SomethingElse").mkdir()
    assert find_installs(tmp_path) == []


def test_case_insensitive_folder_names(tmp_path):
    make(tmp_path, "discordptb", "1.0.5")
    [inst] = find_installs(tmp_path)
    assert inst.channel == "PTB"


def test_missing_or_empty_base(tmp_path):
    assert find_installs(tmp_path / "nope") == []
    assert find_installs(tmp_path) == []


def test_defaults_to_localappdata_env(tmp_path, monkeypatch):
    make(tmp_path, "Discord", "1.0.7")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    [inst] = find_installs()
    assert inst.app_version == "1.0.7"


def test_install_is_frozen_and_hashable(tmp_path):
    make(tmp_path, "Discord", "1.0.7")
    [inst] = find_installs(tmp_path)
    assert hash(inst) == hash(find_installs(tmp_path)[0])
    assert inst.to_dict()["channel"] == "Stable"
