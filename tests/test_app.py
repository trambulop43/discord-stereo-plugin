import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import make_fake_install as mfi
from stereopatch import app, engine, process

ROOT = Path(__file__).resolve().parents[1]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def inst_of(env_install):
    [i] = app.list_installs()
    return i


# ------------------------------------------------------------------ discovery / preview
def test_list_installs_and_preview(env_install):
    inst = inst_of(env_install)
    before = env_install.read()
    rep = app.preview(inst, ["stereo"])
    assert rep.dry_run and {r.sig_id: r.status for r in rep.results} == {
        "test-stereo": "applied", "test-highpass": "skipped",
        "test-bitrate": "skipped", "test-gain": "skipped",
        "js-stereo-channels": "applied", "js-bitrate-target": "skipped"}
    assert env_install.read() == before


def test_preview_needs_no_license(env_install):
    inst = inst_of(env_install)
    sys.modules["stereopatch.gate"] = None        # importing it would fail
    app.preview(inst, None)


# ------------------------------------------------------------------ gate
def test_run_patch_calls_gate_and_patches(env_install, fake_gate):
    inst = inst_of(env_install)
    rep = app.run_patch(inst, ["stereo", "gain"])
    assert rep.outcome == engine.OUTCOME_APPLIED
    assert fake_gate.calls[0] is None and set(fake_gate.calls[1:]) == {"stereo", "gain"}
    assert app.get_status(inst)["state"] == "partial"


def test_run_patch_default_features_gate_every_signature_feature(env_install, fake_gate):
    app.run_patch(inst_of(env_install))
    assert set(fake_gate.calls[1:]) == {"stereo", "highpass", "bitrate", "gain"}


def test_run_patch_refuses_without_license(env_install, fake_gate):
    inst = inst_of(env_install)
    before = env_install.read()
    fake_gate.fail = "no license"
    with pytest.raises(fake_gate.LicenseError):
        app.run_patch(inst, None)
    assert env_install.read() == before
    assert not (inst.module_dir / "stereopatch.json").exists()


def test_run_patch_refuses_even_dry_run_without_license(env_install, fake_gate):
    fake_gate.fail = "no license"
    with pytest.raises(fake_gate.LicenseError):
        app.run_patch(inst_of(env_install), None, dry_run=True)


def test_run_patch_fails_closed_when_gate_missing(env_install):
    inst = inst_of(env_install)
    before = env_install.read()
    sys.modules["stereopatch.gate"] = None       # simulates the module not being importable
    with pytest.raises(app.GateUnavailableError):
        app.run_patch(inst, None)
    assert env_install.read() == before


def test_gate_is_not_imported_at_module_import():
    code = ("import sys; sys.path.insert(0, sys.argv[1]); "
            "import stereopatch.app, stereopatch.cli; "
            "print('stereopatch.gate' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code, str(ROOT / "src")],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert out == "False"


# ------------------------------------------------------------------ closing Discord
def test_run_patch_dry_run_never_closes_discord(env_install, fake_gate, procs):
    procs.processes = [("Discord.exe", 1)]
    rep = app.run_patch(inst_of(env_install), None, dry_run=True, close_discord=True)
    assert rep.dry_run and procs.kill_calls == []


def test_close_declined_blocks_patch(env_install, fake_gate, procs):
    inst = inst_of(env_install)
    procs.processes = [("Discord.exe", 1)]
    before = env_install.read()
    rep = app.run_patch(inst, None, close_discord=True, confirm=lambda: False)
    assert rep.outcome == engine.OUTCOME_DISCORD_RUNNING and not rep.ok and rep.error
    assert procs.kill_calls == [] and env_install.read() == before


def test_close_with_confirm_then_patch(env_install, fake_gate, procs):
    procs.processes = [("Discord.exe", 1), ("Discord.exe", 2)]
    rep = app.run_patch(inst_of(env_install), None, close_discord=True, confirm=lambda: True)
    assert rep.outcome == engine.OUTCOME_APPLIED and procs.processes == []


def test_close_without_confirm_means_caller_consented(env_install, fake_gate, procs):
    procs.processes = [("DiscordPTB.exe", 7)]
    rep = app.run_patch(inst_of(env_install), None, close_discord=True)
    assert rep.outcome == engine.OUTCOME_APPLIED and procs.processes == []


def test_no_close_requested_never_kills(env_install, fake_gate, procs, monkeypatch):
    procs.processes = [("Discord.exe", 1)]
    monkeypatch.setattr(engine, "_check_writable",
                        lambda p: (_ for _ in ()).throw(PermissionError(13, "in use")))
    rep = app.run_patch(inst_of(env_install), None)
    assert rep.outcome == engine.OUTCOME_LOCKED
    assert "PIDs [1]" in rep.error
    assert procs.kill_calls == []


# ------------------------------------------------------------------ on / off  (user_disabled)
def test_patch_then_disable_keeps_it_off(env_install, fake_gate):
    inst = inst_of(env_install)
    original = env_install.read()
    assert app.repatch_allowed(inst) and not app.is_user_disabled(inst)
    app.run_patch(inst, None)
    assert app.get_status(inst)["user_disabled"] is False

    assert app.run_disable(inst) is True
    assert env_install.read() == original
    assert app.is_user_disabled(inst) and not app.repatch_allowed(inst)
    st = app.get_status(inst)
    assert st["user_disabled"] is True and st["state"] == "original"


def test_run_restore_sets_flag_after_success_only(env_install, fake_gate, monkeypatch):
    inst = inst_of(env_install)
    app.run_patch(inst, None)
    monkeypatch.setattr(engine, "_check_writable",
                        lambda p: (_ for _ in ()).throw(PermissionError(13, "in use")))
    assert app.run_restore(inst) is False                 # locked: still patched, flag untouched
    assert app.is_user_disabled(inst) is False
    monkeypatch.undo()
    assert app.run_restore(inst) is True
    assert app.is_user_disabled(inst) is True


def test_run_disable_records_intent_even_if_restore_blocked(env_install, fake_gate, monkeypatch):
    inst = inst_of(env_install)
    app.run_patch(inst, None)
    monkeypatch.setattr(engine, "_check_writable",
                        lambda p: (_ for _ in ()).throw(PermissionError(13, "in use")))
    assert app.run_disable(inst) is False
    assert app.is_user_disabled(inst) is True and not app.repatch_allowed(inst)


def test_disable_on_never_patched_install(env_install):
    inst = inst_of(env_install)
    assert app.run_disable(inst) is True            # nothing to restore, flag still persists
    assert app.is_user_disabled(inst) is True
    rep = app.run_restore_report(inst)
    assert rep.ok and rep.outcome == "nothing_to_restore"


def test_explicit_patch_turns_it_back_on(env_install, fake_gate):
    inst = inst_of(env_install)
    app.run_patch(inst, None)
    app.run_disable(inst)
    assert not app.repatch_allowed(inst)
    rep = app.run_enable(inst, None)                 # alias of run_patch
    assert rep.outcome == engine.OUTCOME_APPLIED
    assert app.repatch_allowed(inst) and app.get_status(inst)["user_disabled"] is False
    assert app.get_status(inst)["state"] == "patched"


def test_dry_run_does_not_clear_the_flag(env_install, fake_gate):
    inst = inst_of(env_install)
    app.run_disable(inst)
    app.run_patch(inst, None, dry_run=True)
    assert app.is_user_disabled(inst)


def test_failed_patch_does_not_clear_the_flag(env_install, fake_gate):
    inst = inst_of(env_install)
    app.run_disable(inst)
    env_install.voice_node.write_bytes(b"\x00" * 4096)    # nothing matches
    rep = app.run_patch(inst, None)
    assert rep.outcome == engine.OUTCOME_SIGNATURE_PROBLEM
    assert app.is_user_disabled(inst)


def test_disabled_flag_survives_discord_update(env_install, fake_gate):
    inst = inst_of(env_install)
    app.run_patch(inst, None)
    app.run_disable(inst)
    mfi.build_fake_install(env_install.local_app_data, app_version="1.0.9300", module_n=2, seed=3)
    [new] = app.list_installs()
    assert new.app_version == "1.0.9300"
    assert not app.repatch_allowed(new)


def test_update_needed_status_after_discord_update(env_install, fake_gate):
    inst = inst_of(env_install)
    app.run_patch(inst, None)
    env_install.voice_node.write_bytes(mfi.make_module_bytes(seed=11)[0])
    st = app.get_status(inst)
    assert st["state"] == "update_needed" and st["patched"] is False and st["needs_repatch"]
    # user explicitly switched off: still update_needed (file-wise) but nothing to re-patch
    app.run_disable(inst)
    st = app.get_status(inst)
    assert st["user_disabled"] and st["needs_repatch"] is False


# ------------------------------------------------------------------ restore needs no license
def test_restore_never_touches_the_gate_in_process(env_install, fake_gate):
    inst = inst_of(env_install)
    app.run_patch(inst, None)
    fake_gate.calls.clear()
    sys.modules["stereopatch.gate"] = None          # gate cannot be imported at all
    assert app.run_restore(inst) is True
    assert app.run_disable(inst) is True
    assert app.get_status(inst)["user_disabled"] is True
    assert app.repatch_allowed(inst) is False


def test_restore_runs_without_importing_gate_in_a_fresh_interpreter(env_install, fake_gate):
    """Patch with the fake gate, then restore in a clean process where no gate exists."""
    inst = inst_of(env_install)
    original = env_install.read()
    app.run_patch(inst, None)
    code = (
        "import sys\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from stereopatch import app\n"
        "[i] = app.list_installs()\n"
        "ok = app.run_restore(i)\n"
        "off = app.run_disable(i)\n"
        "st = app.get_status(i)\n"
        "print(ok, off, st['user_disabled'], st['state'], 'stereopatch.gate' in sys.modules)\n"
    )
    env = dict(os.environ, LOCALAPPDATA=str(env_install.local_app_data))
    env.pop("PYTHONPATH", None)
    out = subprocess.run([sys.executable, "-c", code, str(ROOT / "src")], env=env,
                         capture_output=True, text=True, check=True).stdout.split()
    assert out == ["True", "True", "True", "original", "False"]
    assert env_install.read() == original


# ------------------------------------------------------------------ status
def test_get_status_contains_everything_the_gui_needs(env_install, fake_gate):
    inst = inst_of(env_install)
    st = app.get_status(inst)
    for key in ("channel", "app_version", "state", "patched", "backup_present",
                "user_disabled", "sha256", "signatures", "update_needed"):
        assert key in st
    native = {k: v for k, v in st["signatures"].items() if not k.startswith("js-")}
    assert st["state"] == "original" and set(native.values()) == {"applied"}
    assert st["signatures"]["js-stereo-channels"] == "applied"
    assert st["js"]["hooked"] is False
    json.dumps(st)                                   # JSON-serializable


def test_get_status_survives_broken_signatures(env_install, sig_dir):
    (sig_dir / "bad.json").write_text("{nope")
    st = app.get_status(inst_of(env_install))
    assert "signature_error" in st and st["state"] == "unknown"
