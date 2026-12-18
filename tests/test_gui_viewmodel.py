"""View-model / state functions: no display needed."""
from __future__ import annotations

import time
from types import SimpleNamespace as NS

from stereopatch.gui import viewmodel as vm


# ---- text helpers -----------------------------------------------------------
def test_shorten_path_keeps_tail_and_marks_cut():
    p = r"C:\Users\someone\AppData\Local\Discord\app-1.0.9274\modules\discord_voice-1\discord_voice"
    out = vm.shorten_path(p, 50)
    assert out.startswith("\u2026\\")
    assert out.endswith(r"discord_voice-1\discord_voice")
    assert len(out) <= 52
    assert vm.shorten_path(r"C:\short", 50) == r"C:\short"


def test_shorten_path_posix_separator():
    out = vm.shorten_path("/home/a/b/c/d/e/f/g/h/i/j/k/l/m/n", 16)
    assert out.startswith("\u2026/") and out.endswith("n")


def test_format_machine_id_groups_and_wraps():
    mid = "0123456789abcdef" * 4
    text = vm.format_machine_id(mid)
    lines = text.split("\n")
    assert lines[0] == "01234567 89abcdef 01234567 89abcdef"
    assert len(lines) == 2
    assert vm.format_machine_id("") == "unavailable"


def test_format_expiry():
    now = 1_700_000_000
    assert vm.format_expiry(0, now) == "never expires"
    soon = vm.format_expiry(now + 5 * 86400 + 10, now)
    assert soon.startswith("expires") and "5d left" in soon
    far = vm.format_expiry(now + 400 * 86400, now)
    assert far.startswith("expires") and "left" not in far
    assert vm.format_expiry(now - 86400, now).startswith("expired")


def test_clean_token_and_looks_like_token():
    raw = '  "eyJhbGciOiJ.c2lnbmF0dXJlLWJ5dGVzLWhlcmU"\r\n'
    assert vm.clean_token(raw) == "eyJhbGciOiJ.c2lnbmF0dXJlLWJ5dGVzLWhlcmU"
    assert vm.looks_like_token(raw)
    assert not vm.looks_like_token("")
    assert not vm.looks_like_token("no-dot-here-but-long-enough-text-xxxxxxxx")
    assert not vm.looks_like_token("a.b.c" + "x" * 40)
    assert not vm.looks_like_token("short.tok")


# ---- licence ----------------------------------------------------------------
def test_classify_license():
    assert vm.classify_license(True, "ok") == "licensed"
    assert vm.classify_license(False, "token expired") == "expired"
    assert vm.classify_license(False, "No license installed") == "none"
    assert vm.classify_license(False, "license file not found") == "none"
    assert vm.classify_license(False, "bad signature") == "invalid"
    assert vm.classify_license(False, "wrong machine") == "invalid"
    # expiry timestamp in the past with a vague reason still reads as expired
    assert vm.classify_license(False, "rejected", expires=100, now=200) == "expired"


def test_license_from_result_duck_typing():
    res = NS(valid=True, reason="ok", licensee="Alex", features=("stereo", "gain"), expires=0)
    info = vm.license_from_result(res)
    assert info.state == "licensed" and info.valid and info.licensee == "Alex"
    assert info.features == ("stereo", "gain")
    bad = vm.license_from_result(NS(valid=False, reason="expired", licensee="Alex", features=(), expires=5))
    assert bad.state == "expired" and not bad.valid


def test_license_badge_texts():
    now = time.time()
    lic = vm.LicenseInfo("licensed", True, "Alex", int(now) + 86400 * 100)
    pill = vm.license_badge(lic, now)
    assert pill.tone == "ok" and pill.text.startswith("Licensed to Alex \u00b7 expires")
    assert vm.license_badge(vm.LicenseInfo()).text == "Not activated"
    assert vm.license_badge(vm.LicenseInfo("expired")).text == "Expired"
    assert vm.license_badge(vm.LicenseInfo("invalid")) == vm.Pill("Invalid", "error")
    anon = vm.license_badge(vm.LicenseInfo("licensed", True, None, 0), now)
    assert "this machine" in anon.text and "never expires" in anon.text


def test_license_headline_covers_states():
    for st in ("licensed", "none", "expired", "invalid"):
        title, detail = vm.license_headline(vm.LicenseInfo(st))
        assert title and detail
    assert "Restore" in vm.license_headline(vm.LicenseInfo("none"))[1]


# ---- install state / controls --------------------------------------------------
def test_normalize_status_key_variants():
    st = vm.normalize_status({"patched": True, "backup": True, "user_disabled": False})
    assert st.patched and st.backup_present and not st.user_disabled
    st2 = vm.normalize_status({"is_patched": 1, "has_backup": 1, "disabled": 1, "needs_update": 1})
    assert st2.patched and st2.backup_present and st2.user_disabled and st2.update_needed
    assert vm.normalize_status(None) == vm.InstallStatus()
    assert vm.normalize_status({"patched": None}).patched is False


def test_install_state_priority():
    S = vm.InstallStatus
    assert vm.install_state(S(patched=True), True) == vm.InstallState("active", vm.Pill("Active", "ok"), True)
    off = vm.install_state(S(user_disabled=True), True)
    assert off.code == "off" and off.pill.text == "Off \u00b7 original restored" and not off.active
    # user chose OFF: stays OFF even if Discord updated underneath and even without a licence
    assert vm.install_state(S(user_disabled=True, update_needed=True), False).code == "off"
    assert vm.install_state(S(update_needed=True), True).pill == vm.Pill("Update needed", "warn")
    assert vm.install_state(S(), False).pill == vm.Pill("Locked", "accent")
    assert vm.install_state(S(), True).pill == vm.Pill("Not patched", "neutral")
    # an active patch is shown as active whatever the licence says (OFF must stay reachable)
    assert vm.install_state(S(patched=True), False).active


def test_patch_controls_locked_keeps_restore_and_off():
    st = vm.install_state(vm.InstallStatus(), licensed=False)
    c = vm.patch_controls(st, licensed=False, busy=False, has_install=True)
    assert not c.patch_enabled and not c.dry_run_enabled
    assert c.restore_enabled and c.master_enabled     # never licence-gated
    assert c.show_activate


def test_patch_controls_licensed_and_busy():
    st = vm.install_state(vm.InstallStatus(), licensed=True)
    c = vm.patch_controls(st, True, False, True)
    assert c.patch_enabled and c.dry_run_enabled and c.restore_enabled and not c.show_activate
    assert c.patch_label == "Patch Discord"
    busy = vm.patch_controls(st, True, True, True)
    assert not (busy.patch_enabled or busy.restore_enabled or busy.master_enabled)


def test_patch_controls_labels_per_state():
    lab = lambda s: vm.patch_controls(vm.install_state(s, True), True, False, True).patch_label  # noqa: E731
    assert lab(vm.InstallStatus(patched=True)) == "Re-apply patch"
    assert lab(vm.InstallStatus(update_needed=True)) == "Patch new version"


def test_patch_controls_no_install():
    st = vm.install_state(vm.InstallStatus(), True)
    c = vm.patch_controls(st, True, False, has_install=False)
    assert not (c.patch_enabled or c.restore_enabled or c.master_enabled or c.show_activate)


# ---- features / signatures -------------------------------------------------------
def test_signature_status_by_feature_any_unverified_wins():
    sigs = [NS(feature="stereo", status="verified"), NS(feature="stereo", status="unverified"),
            NS(feature="bitrate", status="verified"), NS(feature=None, status="verified")]
    out = vm.signature_status_by_feature(sigs)
    assert out == {"stereo": "unverified", "bitrate": "verified"}


def test_build_features_defaults_and_order():
    feats = vm.build_features({"stereo": "unverified", "gain": "verified"})
    assert [f.key for f in feats] == ["stereo", "highpass", "gain", "bitrate", "noise"]
    assert [f.signature for f in feats] == ["unverified", "missing", "verified", "missing", "missing"]
    assert all(f.description and f.tooltip for f in feats)
    # basic toggles are on by default, the opt-in (advanced) ones are off
    assert {f.key: (f.group, f.default_on) for f in feats} == {
        "stereo": ("basic", True), "highpass": ("basic", True), "gain": ("basic", True),
        "bitrate": ("advanced", False), "noise": ("advanced", False)}
    assert vm.BASIC_KEYS == ("stereo", "highpass", "gain") and vm.ADVANCED_KEYS == ("bitrate", "noise")


def test_bitrate_text_states_the_384_kbps_floor():
    bitrate = next(f for f in vm.build_features({}) if f.key == "bitrate")
    assert "384" in bitrate.label and "384" in bitrate.description and "384" in bitrate.tooltip
    assert "384" in vm.ADVANCED_NOTE and "off by default" in vm.ADVANCED_NOTE


SIGS = [
    NS(id="stereo-a", feature="stereo", default=True, status="unverified", builds=("1.0.9274",)),
    NS(id="gain-agc-a", feature="gain", default=True, status="unverified", builds=("1.0.9274",)),
    NS(id="gain-ns-a", feature="gain", default=False, status="unverified", builds=("1.0.9274",)),
    NS(id="gain-ns-b", feature="gain", default=False, status="unverified", builds=("1.0.9274",)),
    NS(id="bitrate-a", feature="bitrate", default=False, status="verified", builds=("1.0.9274",)),
    NS(id="highpass-old", feature="highpass", default=True, status="unverified", builds=("0.9.0",)),
]


def test_signature_ids_split_default_and_opt_in_signatures_of_one_feature():
    assert vm.signature_ids("gain", SIGS, "1.0.9274") == ["gain-agc-a"]          # basic: default sigs only
    assert vm.signature_ids("noise", SIGS, "1.0.9274") == ["gain-ns-a", "gain-ns-b"]
    assert vm.signature_ids("bitrate", SIGS, "1.0.9274") == ["bitrate-a"]
    assert vm.signature_ids("highpass", SIGS, "1.0.9274") == []                  # other build only
    assert vm.signature_ids("highpass", SIGS, None) == ["highpass-old"]          # build unknown: no filter


def test_signature_status_by_key():
    out = vm.signature_status_by_key(SIGS, "1.0.9274")
    assert out == {"stereo": "unverified", "gain": "unverified", "bitrate": "verified", "noise": "unverified"}


# ---- core states -----------------------------------------------------------------------
def test_normalize_status_reads_the_core_state_field():
    st = vm.normalize_status({"state": "patched", "patched": True, "backup_present": True, "user_disabled": False})
    assert st.patched and st.state == "patched" and not st.partial
    assert vm.normalize_status({"state": "update_needed"}).update_needed
    assert vm.normalize_status({"state": "missing"}).missing
    assert vm.normalize_status({"state": "original"}).patched is False


def test_install_state_partial_and_custom_sets():
    S = vm.InstallStatus
    broken = S(state="partial", raw={"signatures": {"a": "already", "b": "no_match"}})
    assert broken.broken and not broken.custom_set
    pill = vm.install_state(broken, True).pill
    assert (pill.text, pill.tone) == ("Partly patched", "warn") and vm.install_state(broken, True).active
    # only some features were applied on purpose (e.g. advanced-only): that is an active custom set
    custom = S(state="partial", raw={"signatures": {"a": "already", "b": "applied", "c": "skipped"}})
    assert custom.custom_set
    assert vm.install_state(custom, True) == vm.InstallState("active", vm.Pill("Active \u00b7 custom set", "ok"), True)
    assert vm.patch_controls(vm.install_state(broken, True), True, False, True).patch_label == "Complete patch"
    # without per-signature info a partial is treated as broken (safe side)
    assert S(state="partial").broken


def test_install_state_off_pending_and_missing():
    S = vm.InstallStatus
    pending = vm.install_state(S(patched=True, user_disabled=True, state="patched"), True)
    assert pending.active and pending.pill.tone == "warn" and "off pending" in pending.pill.text
    gone = vm.install_state(S(state="missing"), True)
    assert gone.code == "missing" and gone.pill.tone == "error"
    c = vm.patch_controls(gone, True, False, True)
    assert not c.patch_enabled and c.restore_enabled and c.master_enabled


# ---- reports / steps -----------------------------------------------------------------
def _report(*pairs, dry=False):
    return NS(results=[NS(sig_id=i, status=s, detail="") for i, s in pairs], dry_run=dry,
              sha_before="AA", sha_after="BB", backup=None)


def test_summarize_report_ok_and_failure():
    ok = vm.summarize_report(_report(("a", "applied"), ("b", "already")))
    assert ok.ok and "1 change(s) applied" in ok.summary and "1 already" in ok.summary
    bad = vm.summarize_report(_report(("a", "applied"), ("b", "ambiguous")))
    assert not bad.ok and "did not match" in bad.summary
    dry = vm.summarize_report(_report(("a", "applied")), dry_run=True)
    assert dry.dry_run and dry.summary.startswith("Dry run")
    assert not vm.summarize_report(_report()).ok


def _core_report(outcome, error="", pairs=(("a", "applied"), ("b", "already")), dry=False):
    rep = _report(*pairs, dry=dry)
    rep.outcome, rep.error = outcome, error
    return rep


def test_summarize_report_uses_the_core_outcome_and_friendly_text():
    ok = vm.summarize_report(_core_report("applied"))
    assert ok.ok and ok.kind == "" and ok.outcome == "applied" and "1 change(s) applied" in ok.summary
    assert vm.summarize_report(_core_report("already")).summary.startswith("Already patched")
    dry = vm.summarize_report(_core_report("applied", dry=True), dry_run=True)
    assert dry.ok and dry.summary.startswith("Dry run")
    expect = {"partial": "signature", "signature_problem": "signature", "no_signatures": "other",
              "locked": "running", "discord_running": "running", "error": "other"}
    for outcome, kind in expect.items():
        info = vm.summarize_report(_core_report(outcome, "boom"))
        assert not info.ok and info.kind == kind and info.summary, outcome
        assert "Traceback" not in info.summary
    assert "boom" in vm.summarize_report(_core_report("error", "boom")).summary
    assert "Close Discord" in vm.summarize_report(_core_report("locked")).summary


def test_restore_message_kinds():
    assert vm.restore_message("no_backup")[1] == "other" and "backup" in vm.restore_message("no_backup")[0]
    assert vm.restore_message("locked")[1] == "running"
    assert vm.restore_message("discord_running")[1] == "running"
    assert vm.restore_message("weird", "detail text") == ("detail text", "other")


def test_steps_for():
    assert vm.steps_for("patch") == ["close", "backup", "patch", "verify"]
    assert vm.steps_for("patch", dry_run=True) == ["scan", "verify"]
    assert vm.steps_for("disable")[1] == "restore"
    assert all(k in vm.STEP_LABELS for k in vm.steps_for("patch") + vm.steps_for("restore"))
    assert [vm.STEP_LABELS[k] for k in vm.steps_for("patch")] == ["Closing Discord", "Backing up", "Patching",
                                                                   "Verifying"]


# ---- log buffer -------------------------------------------------------------------------
def test_log_buffer_listeners_and_limits():
    buf = vm.LogBuffer(maxlen=3)
    seen = []
    buf.subscribe(seen.append)
    for i in range(5):
        buf.add("info", f"line {i}")
    assert [ln.text for ln in buf.lines()] == ["line 2", "line 3", "line 4"]
    assert len(seen) == 5
    assert "line 4" in buf.as_text()
    buf.clear()
    assert buf.lines() == []


def test_report_headline_picks_title_and_tone():
    ok = vm.ReportInfo(True, False, "x", outcome="applied")
    assert vm.report_headline(ok, "Patched Discord Stable") == ("Patched Discord Stable", "ok")
    assert vm.report_headline(vm.ReportInfo(True, True, "x", outcome="applied")) == ("Dry run complete", "info")
    assert vm.report_headline(vm.ReportInfo(True, False, "x", outcome="already")) == ("Already patched", "ok")
    cases = {"discord_running": ("Discord is still running", "warn"), "locked": ("Voice module is locked", "warn"),
             "signature_problem": ("Build not supported", "error"), "partial": ("Patched partly", "warn"),
             "no_signatures": ("Nothing to patch for this build", "warn"), "error": ("Patch did not complete", "error")}
    for outcome, want in cases.items():
        assert vm.report_headline(vm.ReportInfo(False, False, "x", outcome=outcome)) == want
    assert vm.report_headline(vm.ReportInfo(False, False, "x", kind="license"))[1] == "warn"
    assert vm.report_headline(vm.ReportInfo(False, False, "x"))[0] == "Patch did not complete"
