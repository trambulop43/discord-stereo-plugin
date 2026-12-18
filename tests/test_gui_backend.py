"""Backend adapter (against fake core modules) and the demo backend. No display, no real Discord."""
from __future__ import annotations

import builtins
import sys
import types
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from stereopatch.gui import backend as be
from stereopatch.gui import demo_backend as demo
from stereopatch.gui.viewmodel import BackendError, InstallInfo, LicenseInfo


class LicenseError(Exception):
    """Same class name the real gate raises (the adapter maps by name)."""


@dataclass(frozen=True)
class FakeInstall:
    channel: str = "Stable"
    root: Path = Path(r"C:\fake\Discord")
    app_version: str = "1.0.9274"
    module_dir: Path = Path(r"C:\fake\Discord\app-1.0.9274\modules\discord_voice-1\discord_voice")


def _report(statuses=(("sig-a", "applied"), ("sig-b", "applied")), dry=False):
    return NS(results=[NS(sig_id=i, status=s, detail="") for i, s in statuses], dry_run=dry,
              sha_before="AA", sha_after=None if dry else "BB", backup=None)


@pytest.fixture
def core(monkeypatch):
    """Install fake stereopatch.app / license / discovery / signatures modules."""
    st = dict(licensed=True, patched=False, user_disabled=False, saved=[], calls=[], token_ok=True,
              confirm_called=False)
    inst = FakeInstall()

    app = types.ModuleType("stereopatch.app")
    app.list_installs = lambda: [inst]
    app.get_status = lambda install: {"patched": st["patched"], "backup_present": st["patched"],
                                      "user_disabled": st["user_disabled"]}

    def run_patch(install, features, *, close_discord=False, dry_run=False, confirm=None):
        st["calls"].append(("run_patch", set(features), close_discord, dry_run))
        if not st["licensed"]:
            raise LicenseError("a valid license is required")
        if close_discord and confirm is not None:
            st["confirm_called"] = bool(confirm())
        if not dry_run:
            st["patched"], st["user_disabled"] = True, False
        return _report(dry=dry_run)

    def run_disable(install, close_discord=False, confirm=None):
        st["calls"].append(("run_disable", close_discord))
        if close_discord and confirm is not None:
            confirm()
        st["patched"], st["user_disabled"] = False, True
        return True

    app.run_patch, app.run_disable = run_patch, run_disable
    app.run_restore = lambda install: (st["calls"].append(("run_restore",)), True)[1]

    lic = types.ModuleType("stereopatch.license")
    lic.machine_id = lambda: "ab" * 32
    lic.current_license = lambda: NS(valid=st["licensed"], reason="ok" if st["licensed"] else "No license installed",
                                     licensee="Alex" if st["licensed"] else None, features=("stereo",), expires=0)
    lic.verify_token = lambda token, machine=None, now=None: NS(
        valid=st["token_ok"], reason="ok" if st["token_ok"] else "bad signature", licensee="Alex",
        features=("stereo",), expires=0)
    lic.save_token = lambda token: st["saved"].append(token)

    disc = types.ModuleType("stereopatch.discovery")
    disc.find_installs = lambda *a, **k: [inst]

    sigs = types.ModuleType("stereopatch.signatures")
    sigs.load_signatures = lambda *a, **k: [
        NS(feature="stereo", status="unverified", builds=["1.0.9274"]),
        NS(feature="bitrate", status="verified", builds=["1.0.9274"]),
        NS(feature="gain", status="verified", builds=["9.9.9"]),
    ]
    for name, mod in (("app", app), ("license", lic), ("discovery", disc), ("signatures", sigs)):
        monkeypatch.setitem(sys.modules, f"stereopatch.{name}", mod)
    st["app"], st["lic"], st["inst"] = app, lic, inst
    return st


def _first(backend) -> InstallInfo:
    return backend.list_installs()[0]


# ---- selection -------------------------------------------------------------------------
def test_real_modules_available_and_selection(core):
    assert be.real_modules_available()
    assert isinstance(be.get_backend(), be.RealBackend)
    forced = be.get_backend(demo=True, delay=0)
    assert isinstance(forced, demo.DemoBackend) and forced.forced


def test_falls_back_to_demo_when_a_core_module_is_missing(monkeypatch):
    def fake_import(name):
        raise ImportError(name)

    monkeypatch.setattr(be, "_import", fake_import)
    assert not be.real_modules_available()
    b = be.get_backend(delay=0)
    assert isinstance(b, demo.DemoBackend) and b.demo and not b.forced


# ---- discovery / status -----------------------------------------------------------------
def test_list_installs_maps_fields(core):
    inst = _first(be.RealBackend())
    assert (inst.channel, inst.app_version) == ("Stable", "1.0.9274")
    assert inst.module_dir.endswith(r"discord_voice-1\discord_voice")
    assert inst.handle is core["inst"]
    assert inst.title == "Discord Stable"


def test_get_status_reads_user_disabled(core):
    b = be.RealBackend()
    core["user_disabled"] = True
    assert b.get_status(_first(b)).user_disabled
    assert b.is_user_disabled(_first(b))


def test_feature_signatures_filter_by_build_and_default_missing(core):
    b = be.RealBackend()
    sigs = b.feature_signatures(_first(b))
    assert sigs == {"stereo": "unverified", "highpass": "missing", "bitrate": "verified", "gain": "missing"}


def test_feature_signatures_unknown_means_unverified(core, monkeypatch):
    sigs_mod = sys.modules["stereopatch.signatures"]

    def boom(*a, **k):
        raise RuntimeError("cannot load")

    monkeypatch.setattr(sigs_mod, "load_signatures", boom)
    assert set(be.RealBackend().feature_signatures().values()) == {"unverified"}


# ---- patch / enable / disable / restore ----------------------------------------------------
def test_run_patch_passes_features_and_closes_discord_through_confirm(core):
    b = be.RealBackend()
    steps = []
    report = b.run_patch(_first(b), ["stereo", "gain"], progress=steps.append)
    assert report.ok and not report.dry_run
    name, feats, close, dry = core["calls"][0]
    assert (name, feats, close, dry) == ("run_patch", {"stereo", "gain"}, True, False)
    assert core["confirm_called"]
    assert steps[0] in ("backup", "close") and "patch" in steps and steps[-1] == "verify"
    assert "close" in steps                      # emitted by the confirm callback


def test_run_patch_dry_run_never_closes_discord(core):
    b = be.RealBackend()
    steps = []
    report = b.run_patch(_first(b), ["stereo"], dry_run=True, progress=steps.append)
    assert report.dry_run and report.ok
    assert core["calls"][0][2:] == (False, True)
    assert "close" not in steps and steps == ["scan", "verify"]
    assert not core["patched"]


def test_run_patch_maps_license_error(core):
    core["licensed"] = False
    b = be.RealBackend()
    with pytest.raises(BackendError) as ei:
        b.run_patch(_first(b), ["stereo"])
    assert ei.value.kind == "license"


def test_run_patch_flags_unverified_result(core, monkeypatch):
    # core says applied but status afterwards does not read as patched -> report is not ok
    b = be.RealBackend()
    monkeypatch.setattr(core["app"], "get_status", lambda install: {"patched": False})
    report = b.run_patch(_first(b), ["stereo"])
    assert not report.ok and "does not read as patched" in report.summary


def test_run_patch_reports_signature_failures(core, monkeypatch):
    monkeypatch.setattr(core["app"], "run_patch",
                        lambda *a, **k: _report((("sig-a", "applied"), ("sig-b", "no_match"))))
    b = be.RealBackend()
    report = b.run_patch(_first(b), ["stereo"])
    assert not report.ok and "did not match" in report.summary


def test_disable_works_without_a_license(core):
    core["licensed"] = False                       # OFF must never be gated
    b = be.RealBackend()
    steps = []
    assert b.run_disable(_first(b), progress=steps.append) is True
    assert core["calls"][0] == ("run_disable", True)
    assert core["user_disabled"] and "restore" in steps
    assert b.get_status(_first(b)).user_disabled


def test_disable_falls_back_to_restore_on_older_core(core, monkeypatch):
    monkeypatch.delattr(core["app"], "run_disable")
    b = be.RealBackend()
    assert b.run_disable(_first(b)) is True
    assert core["calls"][0] == ("run_restore",)


def test_enable_uses_run_enable_when_present(core, monkeypatch):
    seen = {}

    def run_enable(install, features, close_discord=False, confirm=None):
        seen.update(features=set(features), close=close_discord)
        core["patched"] = True
        return _report()

    monkeypatch.setattr(core["app"], "run_enable", run_enable, raising=False)
    b = be.RealBackend()
    assert b.run_enable(_first(b), ["stereo"]).ok
    assert seen == {"features": {"stereo"}, "close": True}


def test_enable_falls_back_to_run_patch(core):
    b = be.RealBackend()
    assert b.run_enable(_first(b), ["stereo", "highpass"]).ok
    assert core["calls"][0][0] == "run_patch" and core["calls"][0][1] == {"stereo", "highpass"}


def test_enable_without_license_raises_license(core):
    core["licensed"] = False
    b = be.RealBackend()
    with pytest.raises(BackendError) as ei:
        b.run_enable(_first(b), ["stereo"])
    assert ei.value.kind == "license"


def test_restore_returns_bool(core):
    b = be.RealBackend()
    assert b.run_restore(_first(b)) is True


# ---- licence ---------------------------------------------------------------------------------
def test_get_license_and_machine_id(core):
    b = be.RealBackend()
    assert b.machine_id() == "ab" * 32
    info = b.get_license()
    assert info.state == "licensed" and info.licensee == "Alex"
    core["licensed"] = False
    assert b.get_license().state == "none"


def test_get_license_never_raises(core, monkeypatch):
    def boom():
        raise RuntimeError("registry unreadable")

    monkeypatch.setattr(core["lic"], "current_license", boom)
    info = be.RealBackend().get_license()
    assert info.state == "invalid" and "registry" in info.reason


def test_activate_valid_token_is_saved(core):
    b = be.RealBackend()
    info = b.activate("tok.en")
    assert info.valid and core["saved"] == ["tok.en"]


def test_activate_invalid_token_is_not_saved(core):
    core["token_ok"] = False
    b = be.RealBackend()
    info = b.activate("tok.en")
    assert not info.valid and info.state == "invalid" and core["saved"] == []


def test_activate_store_failure_is_io_error(core, monkeypatch):
    def deny(token):
        raise PermissionError("denied")

    monkeypatch.setattr(core["lic"], "save_token", deny)
    with pytest.raises(BackendError) as ei:
        be.RealBackend().activate("tok.en")
    assert ei.value.kind == "io"


# ---- helpers ------------------------------------------------------------------------------------
def test_call_filtered_drops_unknown_kwargs():
    def f(a, *, x=1):
        return a, x

    assert be.call_filtered(f, 1, x=2, nope=3) == (1, 2)

    def g(a, **kw):
        return kw

    assert be.call_filtered(g, 1, anything=5) == {"anything": 5}


def test_map_error_kinds():
    assert be.map_error(LicenseError("x")).kind == "license"
    assert be.map_error(type("SignatureAmbiguous", (Exception,), {})("x")).kind == "signature"
    assert be.map_error(RuntimeError("Discord is running")).kind == "running"
    assert be.map_error(PermissionError("denied")).kind == "io"
    assert be.map_error(ValueError("boom")).kind == "other"
    err = BackendError("e", "license")
    assert be.map_error(err) is err


# ---- demo backend -----------------------------------------------------------------------------
@pytest.fixture
def dm():
    return demo.DemoBackend("licensed", delay=0)


def test_demo_scenarios_cover_every_state():
    for name in demo.SCENARIOS:
        b = demo.DemoBackend(name, delay=0)
        installs = b.list_installs()
        lic = b.get_license()
        if name == "nodiscord":
            assert installs == []
        else:
            assert len(installs) == 2
        assert lic.state == {"unlicensed": "none"}.get(name, name if name in ("expired", "invalid") else "licensed")


def test_demo_unknown_scenario_rejected():
    with pytest.raises(ValueError):
        demo.DemoBackend("nope", delay=0)


def test_demo_patch_then_disable_then_enable(dm):
    inst = _first(dm)
    steps = []
    rep = dm.run_patch(inst, ["stereo", "bitrate"], progress=steps.append)
    assert rep.ok and [ln.sig_id for ln in rep.results] == ["demo-stereo", "demo-bitrate"]
    assert steps == ["close", "backup", "patch", "verify"]
    assert dm.get_status(inst).patched and not dm.is_user_disabled(inst)

    assert dm.run_disable(inst) is True
    st = dm.get_status(inst)
    assert not st.patched and st.user_disabled and dm.is_user_disabled(inst)

    assert dm.run_enable(inst, ["stereo"]).ok
    st = dm.get_status(inst)
    assert st.patched and not st.user_disabled


def test_demo_dry_run_changes_nothing(dm):
    inst = _first(dm)
    steps = []
    rep = dm.run_patch(inst, ["stereo"], dry_run=True, progress=steps.append)
    assert rep.dry_run and steps == ["scan", "verify"]
    assert not dm.get_status(inst).patched


def test_demo_requires_license_to_patch_but_not_to_disable_or_restore():
    b = demo.DemoBackend("unlicensed", delay=0)
    inst = _first(b)
    with pytest.raises(BackendError) as ei:
        b.run_patch(inst, ["stereo"])
    assert ei.value.kind == "license"
    with pytest.raises(BackendError):
        b.run_enable(inst, ["stereo"])
    assert b.run_disable(inst) is True            # always allowed
    assert b.run_restore(inst) is True


def test_demo_needs_at_least_one_feature(dm):
    with pytest.raises(BackendError):
        dm.run_patch(_first(dm), [])


def test_demo_activate_flow():
    b = demo.DemoBackend("unlicensed", delay=0)
    assert b.activate("garbage").state == "invalid"
    assert b.get_license().state == "none"                     # a rejected key changes nothing
    assert b.activate("bad.signaturebad.signature12345").state == "invalid"
    ok = b.activate(demo.DEMO_SAMPLE_TOKEN)
    assert ok.valid and b.get_license().valid
    assert b.run_patch(_first(b), ["stereo"]).ok               # unlocked now


def test_demo_active_and_off_and_update_scenarios():
    assert demo.DemoBackend("active", delay=0).get_status(_first(demo.DemoBackend("active", delay=0))).patched
    off = demo.DemoBackend("off", delay=0)
    assert off.get_status(_first(off)).user_disabled
    upd = demo.DemoBackend("update", delay=0)
    assert upd.get_status(_first(upd)).update_needed


def test_demo_set_scenario_resets_state(dm):
    inst = _first(dm)
    dm.run_patch(inst, ["stereo"])
    dm.set_scenario("licensed")
    assert not dm.get_status(_first(dm)).patched


def test_demo_never_touches_the_disk(dm, monkeypatch):
    def no_io(*a, **k):
        raise AssertionError("demo backend must not do file I/O")

    inst = _first(dm)
    with monkeypatch.context() as m:
        m.setattr(builtins, "open", no_io)
        m.setattr(Path, "exists", no_io)
        m.setattr(Path, "stat", no_io)
        dm.run_patch(inst, ["stereo"])
        dm.run_disable(inst)
        dm.run_restore(inst)
        dm.activate(demo.DEMO_SAMPLE_TOKEN)
        dm.get_license()
        dm.machine_id()
