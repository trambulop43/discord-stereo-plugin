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


def _report(statuses=(("sig-a", "applied"), ("sig-b", "applied")), dry=False, outcome=None, error=None):
    """Duck-typed PatchReport; ``outcome=None`` mimics a core that does not report one."""
    rep = NS(results=[NS(sig_id=i, status=s, detail="") for i, s in statuses], dry_run=dry,
             sha_before="AA", sha_after=None if dry else "BB", backup=None)
    if outcome is not None:
        rep.outcome, rep.error = outcome, error
    return rep


@pytest.fixture
def core(monkeypatch):
    """Install fake stereopatch.app / license / discovery / signatures modules."""
    st = dict(licensed=True, patched=False, user_disabled=False, saved=[], calls=[], token_ok=True,
              confirm_called=False)
    inst = FakeInstall()

    app = types.ModuleType("stereopatch.app")
    app.list_installs = lambda: [inst]
    app.get_status = lambda install: {"patched": st["patched"], "backup_present": st["patched"],
                                      "user_disabled": st["user_disabled"],
                                      "state": "patched" if st["patched"] else "original"}

    def run_patch(install, features=None, *, close_discord=False, dry_run=False, confirm=None, only=None):
        st["calls"].append(("run_patch", features, set(only or ()), close_discord, dry_run))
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
    app.run_enable = run_patch                      # the core defines run_enable = run_patch

    def run_restore_report(install, *, close_discord=False, confirm=None, disable=True):
        st["calls"].append(("run_restore",))
        return NS(ok=st.get("restore_ok", True), outcome=st.get("restore_outcome", "restored"), detail="")

    app.run_restore_report = run_restore_report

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
        NS(id="stereo-a", feature="stereo", default=True, status="unverified", builds=["1.0.9274"]),
        NS(id="stereo-b", feature="stereo", default=True, status="unverified", builds=[]),
        NS(id="bitrate-a", feature="bitrate", default=False, status="verified", builds=["1.0.9274"]),
        NS(id="gain-agc", feature="gain", default=True, status="verified", builds=["9.9.9"]),
        NS(id="gain-ns", feature="gain", default=False, status="unverified", builds=["1.0.9274"]),
    ]
    js = types.ModuleType("stereopatch.jspatches")    # the real hook is covered in test_jspatch.py
    js.JS_PATCHES = ()
    for name, mod in (("app", app), ("license", lic), ("discovery", disc), ("signatures", sigs),
                      ("jspatches", js)):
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
    # gain-agc is for another build -> basic "gain" is missing here; bitrate and noise suppression are opt-in
    assert sigs == {"stereo": "unverified", "highpass": "missing", "gain": "missing",
                    "bitrate": "verified", "noise": "unverified"}


def test_feature_signatures_unknown_means_unverified(core, monkeypatch):
    sigs_mod = sys.modules["stereopatch.signatures"]

    def boom(*a, **k):
        raise RuntimeError("cannot load")

    monkeypatch.setattr(sigs_mod, "load_signatures", boom)
    assert set(be.RealBackend().feature_signatures().values()) == {"unverified"}


# ---- patch / enable / disable / restore ----------------------------------------------------
def test_run_patch_passes_exact_signature_ids_and_closes_discord_through_confirm(core):
    b = be.RealBackend()
    steps = []
    report = b.run_patch(_first(b), ["stereo", "gain"], progress=steps.append)
    assert report.ok and not report.dry_run
    name, feats, only, close, dry = core["calls"][0]
    # features=None + only=ids: "gain" must NOT drag in the opt-in noise-suppression signature
    assert (name, feats, only, close, dry) == ("run_patch", None, {"stereo-a", "stereo-b"}, True, False)
    assert core["confirm_called"]
    assert steps[0] in ("backup", "close") and "patch" in steps and steps[-1] == "verify"
    assert "close" in steps                      # emitted by the confirm callback


def test_run_patch_dry_run_never_closes_discord(core):
    b = be.RealBackend()
    steps = []
    report = b.run_patch(_first(b), ["stereo"], dry_run=True, progress=steps.append)
    assert report.dry_run and report.ok
    assert core["calls"][0][3:] == (False, True)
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


def test_enable_is_a_patch_with_the_same_ids(core):
    b = be.RealBackend()
    assert b.run_enable(_first(b), ["stereo", "highpass"]).ok
    assert core["calls"][0][0] == "run_patch" and core["calls"][0][2] == {"stereo-a", "stereo-b"}
    assert core["calls"][0][3:] == (True, False)


def test_advanced_toggles_select_the_opt_in_signatures_only(core):
    b = be.RealBackend()
    assert b.signature_ids(_first(b), ["bitrate"]) == ["bitrate-a"]
    assert b.signature_ids(_first(b), ["noise"]) == ["gain-ns"]
    assert b.signature_ids(_first(b), ["stereo", "bitrate", "noise"]) == ["stereo-a", "stereo-b", "bitrate-a", "gain-ns"]
    assert b.signature_ids(_first(b), ["highpass"]) == []


def test_run_patch_without_matching_signatures_does_not_call_the_core(core):
    b = be.RealBackend()
    report = b.run_patch(_first(b), ["highpass"])
    assert not report.ok and report.kind == "signature" and core["calls"] == []


def test_run_patch_maps_core_outcomes_to_friendly_messages(core, monkeypatch):
    b = be.RealBackend()
    table = {
        "locked": ("running", "in use"),
        "discord_running": ("running", "still running"),
        "signature_problem": ("signature", "not supported"),
        "no_signatures": ("other", "Nothing was selected"),
        "partial": ("signature", "part of the patch"),
        "error": ("other", "disk is full"),
    }
    for outcome, (kind, text) in table.items():
        monkeypatch.setattr(core["app"], "run_patch", lambda *a, _o=outcome, **k: _report(
            (("sig-a", "applied"), ("sig-b", "no_match")), outcome=_o, error="disk is full"))
        rep = b.run_patch(_first(b), ["stereo"])
        assert not rep.ok and rep.kind == kind and text in rep.summary, outcome
    core["patched"] = True                       # (the fake core is already patched)
    monkeypatch.setattr(core["app"], "run_patch", lambda *a, **k: _report(outcome="already"))
    assert b.run_patch(_first(b), ["stereo"]).summary.startswith("Already patched")


def test_gate_unavailable_and_license_reason_are_mapped(core, monkeypatch):
    class GateUnavailableError(RuntimeError):
        pass

    def no_gate(*a, **k):
        raise GateUnavailableError("licensing gate is unavailable; refusing to patch")

    monkeypatch.setattr(core["app"], "run_patch", no_gate)
    b = be.RealBackend()
    with pytest.raises(BackendError) as ei:
        b.run_patch(_first(b), ["stereo"])
    assert ei.value.kind == "other" and "licensing component" in str(ei.value)

    class RealLicenseError(Exception):
        def __init__(self, reason):
            super().__init__(reason)
            self.reason = reason

    RealLicenseError.__name__ = "LicenseError"
    err = be.map_error(RealLicenseError("License expired on 1 Jan 2030 (UTC)."))
    assert err.kind == "license" and "expired" in str(err)


def test_restore_failure_has_a_friendly_reason(core):
    core["restore_ok"], core["restore_outcome"] = False, "no_backup"
    b = be.RealBackend()
    with pytest.raises(BackendError) as ei:
        b.run_restore(_first(b))
    assert "no backup" in str(ei.value).lower()
    core["restore_outcome"] = "locked"
    with pytest.raises(BackendError) as ei:
        b.run_restore(_first(b))
    assert ei.value.kind == "running"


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


def test_demo_custom_scenario_is_an_active_custom_set():
    b = demo.DemoBackend("custom", delay=0)
    st = b.get_status(_first(b))
    assert st.state == "partial" and st.custom_set and not st.patched
    assert st.raw["signatures"]["demo-bitrate"] == "applied" and st.raw["signatures"]["demo-stereo"] == "skipped"
    # patching only advanced features keeps it a custom set; adding the basic ones makes it a full patch
    b2 = demo.DemoBackend("licensed", delay=0)
    inst = _first(b2)
    assert b2.run_patch(inst, ["bitrate"]).outcome == "applied"
    assert b2.get_status(inst).state == "partial"
    b2.run_patch(inst, ["stereo", "bitrate"])
    assert b2.get_status(inst).patched and b2.get_status(inst).state == ""
