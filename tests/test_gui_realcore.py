"""GUI backend adapter against the REAL core (app/engine/license gate), on a synthetic install.

Everything runs in temp dirs on synthetic bytes (tests/conftest.py points %LocalAppData% at them and
forbids real processes); no real Discord install is read, patched or closed.
"""
from __future__ import annotations

import sys

import pytest

import make_fake_install as mfi
from stereopatch import signatures
from stereopatch.gui import backend as be
from stereopatch.gui import viewmodel as vm


@pytest.fixture
def optin_sigs(tmp_path, monkeypatch, env_install):
    """Like the real signature set: ``test-bitrate`` is opt-in (default: false)."""
    dicts = []
    for d in env_install.signature_dicts:
        d = dict(d)
        if d["id"] == "test-bitrate":
            d["default"] = False
        dicts.append(d)
    out = tmp_path / "sigs_optin"
    mfi.write_signature_files(out, dicts)
    monkeypatch.setattr(signatures, "default_signature_dir", lambda: out)
    return env_install


@pytest.fixture
def gui(optin_sigs, fake_gate, procs):
    backend = be.RealBackend()
    [inst] = backend.list_installs()
    return backend, inst, optin_sigs, fake_gate


def test_real_modules_are_importable_and_selected():
    assert be.real_modules_available()
    assert isinstance(be.get_backend(), be.RealBackend)


def test_list_installs_and_feature_status(gui):
    backend, inst, _fake, _gate = gui
    assert inst.channel == "Stable" and inst.app_version == "1.0.9274" and inst.handle is not None
    sigs = backend.feature_signatures(inst)
    assert sigs["stereo"] == "unverified" and sigs["highpass"] == "unverified" and sigs["gain"] == "unverified"
    assert sigs["bitrate"] == "unverified"       # the opt-in signature
    assert sigs["noise"] == "missing"            # no opt-in gain signature in the synthetic set


def test_basic_toggles_patch_the_default_signatures_only(gui):
    backend, inst, fake, gate = gui
    original = fake.read()
    steps = []
    rep = backend.run_patch(inst, ["stereo", "highpass", "gain"], progress=steps.append)
    assert rep.ok and rep.outcome == "applied" and rep.kind == ""
    # the index.js hook (js-stereo-channels) rides with the Stereo toggle; the opt-in js-bitrate-target does not
    assert {ln.sig_id for ln in rep.results if ln.status == "applied"} == {
        "test-stereo", "test-highpass", "test-gain", "js-stereo-channels"}
    assert fake.read() != original
    assert "stereopatch:begin" in fake.index_js.read_text(encoding="utf-8")
    assert steps[-1] == "verify"
    st = backend.get_status(inst)
    assert st.patched and st.state == "patched"
    assert vm.install_state(st, True).pill.text == "Active"
    # opt-in signature stayed untouched
    skipped = {r["id"]: r["status"] for r in backend_report(inst)}
    assert skipped["test-bitrate"] == "skipped"
    # the licence gate was asked for exactly the features of the selected signatures
    assert set(gate.calls[1:]) == {"stereo", "highpass", "gain"}


def backend_report(inst):
    from stereopatch import app

    return [r.to_dict() for r in app.preview(inst.handle, None).results]


def test_advanced_only_is_an_active_custom_set(gui):
    backend, inst, _fake, _gate = gui
    assert backend.run_patch(inst, ["bitrate"]).ok
    st = backend.get_status(inst)
    assert st.state == "partial" and st.custom_set
    state = vm.install_state(st, True)
    assert state.active and state.pill.text == "Active \u00b7 custom set"


def test_dry_run_writes_nothing_but_still_needs_the_license(gui):
    backend, inst, fake, gate = gui
    before = fake.read()
    rep = backend.run_patch(inst, ["stereo"], dry_run=True)
    assert rep.ok and rep.dry_run and fake.read() == before
    gate.fail = "No license installed"
    with pytest.raises(vm.BackendError) as ei:
        backend.run_patch(inst, ["stereo"], dry_run=True)
    assert ei.value.kind == "license" and "No license" in str(ei.value)


def test_patch_refused_without_license_changes_nothing(gui):
    backend, inst, fake, gate = gui
    before = fake.read()
    gate.fail = "License expired on 1 Jan 2030 (UTC)."
    with pytest.raises(vm.BackendError) as ei:
        backend.run_patch(inst, ["stereo", "highpass"])
    assert ei.value.kind == "license" and "expired" in str(ei.value)
    assert fake.read() == before


def test_missing_gate_module_fails_closed_with_a_friendly_message(gui, monkeypatch):
    backend, inst, fake, _gate = gui
    before = fake.read()
    monkeypatch.setitem(sys.modules, "stereopatch.gate", None)      # import raises ImportError
    with pytest.raises(vm.BackendError) as ei:
        backend.run_patch(inst, ["stereo"])
    assert "licensing component" in str(ei.value) and ei.value.kind == "other"
    assert fake.read() == before


def test_turn_off_needs_no_license_and_restores_the_original(gui):
    backend, inst, fake, gate = gui
    original = fake.read()
    assert backend.run_patch(inst, ["stereo", "highpass", "gain"]).ok
    gate.calls.clear()
    gate.fail = "No license installed"            # no valid license any more
    assert backend.run_disable(inst) is True
    assert fake.read() == original
    assert gate.calls == []                       # turning off never asks the gate
    st = backend.get_status(inst)
    assert st.user_disabled and not st.patched
    assert vm.install_state(st, False).pill.text == "Off \u00b7 original restored"


def test_enable_after_off_clears_the_flag(gui):
    backend, inst, _fake, _gate = gui
    assert backend.run_patch(inst, ["stereo"]).ok
    assert backend.run_disable(inst)
    assert backend.is_user_disabled(inst)
    assert backend.run_enable(inst, ["stereo", "highpass"]).ok
    assert not backend.is_user_disabled(inst)


def test_restore_without_backup_is_a_friendly_noop(gui):
    backend, inst, fake, _gate = gui
    before = fake.read()
    assert backend.run_restore(inst) is True       # not patched: "nothing to restore"
    assert fake.read() == before


def test_restore_after_patch_puts_the_original_back(gui):
    backend, inst, fake, _gate = gui
    original = fake.read()
    assert backend.run_patch(inst, ["stereo", "gain"]).ok
    assert backend.run_restore(inst) is True
    assert fake.read() == original


def test_discord_running_and_not_closable_is_reported_not_forced(optin_sigs, fake_gate, procs):
    procs.processes = [("Discord.exe", 4242)]
    procs.kill_works = False                      # taskkill "succeeds" but Discord keeps running
    backend = be.RealBackend()
    [inst] = backend.list_installs()
    before = optin_sigs.read()
    rep = backend.run_patch(inst, ["stereo"])
    assert not rep.ok and rep.kind == "running" and rep.outcome == "discord_running"
    assert "Discord" in rep.summary
    assert optin_sigs.read() == before


def test_discord_running_and_closable_is_closed_after_confirm(optin_sigs, fake_gate, procs):
    procs.processes = [("Discord.exe", 4242)]
    backend = be.RealBackend()
    [inst] = backend.list_installs()
    rep = backend.run_patch(inst, ["stereo"])
    assert rep.ok and procs.kill_calls            # the GUI's own dialog was the confirmation
    assert procs.processes == []
