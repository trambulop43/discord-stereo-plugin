import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

import make_fake_install as mfi
from stereopatch import discovery, engine
from stereopatch.signatures import Signature


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def statuses(report):
    return {r.sig_id: r.status for r in report.results}


def patch_positions(sig_dict, offset):
    toks = sig_dict["patch"].split()
    return {offset + i: int(t, 16) for i, t in enumerate(toks) if t != "??"}


def artifacts(install):
    """Files next to the module. index.js belongs to the JS hook (tests/test_jspatch.py)."""
    return sorted(p.name for p in install.module_dir.iterdir() if p.name != "index.js")


def build(tmp_path, **kw):
    fake = mfi.build_fake_install(tmp_path / "lad", **kw)
    inst = discovery.find_installs(fake.local_app_data)[0]
    sigs = [Signature.from_dict(d) for d in fake.signature_dicts]
    return fake, inst, sigs


# ------------------------------------------------------------------ plan / dry-run
def test_plan_is_read_only(fake, install, sigs):
    before = fake.read()
    stat = fake.voice_node.stat()
    report = engine.plan(install, sigs)
    assert report.dry_run and not report.wrote
    assert statuses(report) == {s.id: "applied" for s in sigs}
    assert {r.sig_id: r.offsets for r in report.results} == fake.offsets
    assert report.sha_before == hashlib.sha256(before).hexdigest().upper()
    assert report.sha_after is None and report.backup is None
    assert report.sha_predicted and report.sha_predicted != report.sha_before
    assert fake.read() == before
    assert fake.voice_node.stat().st_mtime_ns == stat.st_mtime_ns
    assert artifacts(install) == ["discord_voice.node"]


def test_dry_run_never_writes(fake, install, sigs):
    before = fake.read()
    report = engine.apply(install, sigs, dry_run=True)
    assert report.outcome == engine.OUTCOME_APPLIED and report.dry_run and not report.wrote
    assert fake.read() == before
    assert artifacts(install) == ["discord_voice.node"]
    assert not (install.root / engine.STATE_NAME).exists()


def test_dry_run_prediction_matches_real_apply(fake, install, sigs):
    predicted = engine.plan(install, sigs).sha_predicted
    report = engine.apply(install, sigs)
    assert report.sha_after == predicted == sha(fake.voice_node)


# ------------------------------------------------------------------ apply
def test_apply_patches_exactly_the_planted_bytes(fake, install, sigs):
    original = fake.read()
    report = engine.apply(install, sigs)
    assert report.outcome == engine.OUTCOME_APPLIED and report.ok and report.wrote
    assert statuses(report) == {s.id: "applied" for s in sigs}
    patched = fake.read()
    expected = bytearray(original)
    for d in fake.signature_dicts:
        for off in fake.offsets[d["id"]]:
            for pos, byte in patch_positions(d, off).items():
                expected[pos] = byte
    assert patched == bytes(expected)
    assert len(patched) == len(original)
    changed = [i for i in range(len(original)) if original[i] != patched[i]]
    assert len(changed) > 0
    assert report.sha_before == hashlib.sha256(original).hexdigest().upper()
    assert report.sha_after == sha(fake.voice_node) != report.sha_before


def test_wildcard_bytes_are_preserved(fake, install, sigs):
    off = fake.offsets["test-stereo"][0]
    before = fake.read()[off:off + 12]
    engine.apply(install, sigs)
    after = fake.read()[off:off + 12]
    assert after[:10] == before[:10]            # ?? positions untouched
    assert (before[10], before[11]) == (0x01, 0x74)
    assert (after[10], after[11]) == (0x02, 0xEB)


def test_backup_and_manifest_written_before_patch(fake, install, sigs):
    original = fake.read()
    sha_orig = hashlib.sha256(original).hexdigest().upper()
    report = engine.apply(install, sigs)
    bak = install.module_dir / "discord_voice.node.stereopatch.bak"
    assert report.backup == bak and bak.read_bytes() == original
    manifest = json.loads((install.module_dir / "stereopatch.json").read_text())
    assert manifest["sha256_original"] == sha_orig
    assert manifest["sha256_patched"] == sha(fake.voice_node)
    assert manifest["pristine"] is True and manifest["user_disabled"] is False
    assert {s["id"] for s in manifest["signatures"]} == {s.id for s in sigs}
    assert artifacts(install) == sorted(
        ["discord_voice.node", bak.name, "stereopatch.json"])  # no temp leftovers


def test_backup_exists_before_first_write(fake, install, sigs, monkeypatch):
    seen = {}
    real = engine._atomic_write

    def spy(path, data):
        if path.name == "discord_voice.node":
            seen["bak"] = (install.module_dir / "discord_voice.node.stereopatch.bak").is_file()
            seen["manifest"] = (install.module_dir / "stereopatch.json").is_file()
        return real(path, data)

    monkeypatch.setattr(engine, "_atomic_write", spy)
    engine.apply(install, sigs)
    assert seen == {"bak": True, "manifest": True}


def test_idempotent_second_run_reports_already(fake, install, sigs):
    engine.apply(install, sigs)
    patched = fake.read()
    bak = install.module_dir / "discord_voice.node.stereopatch.bak"
    bak_mtime = bak.stat().st_mtime_ns
    manifest_text = (install.module_dir / "stereopatch.json").read_text()
    report = engine.apply(install, sigs)
    assert report.outcome == engine.OUTCOME_ALREADY and report.ok and not report.wrote
    assert statuses(report) == {s.id: "already" for s in sigs}
    assert fake.read() == patched
    assert bak.stat().st_mtime_ns == bak_mtime
    assert (install.module_dir / "stereopatch.json").read_text() == manifest_text


def test_feature_selection(fake, install, sigs):
    report = engine.apply(install, sigs, {"stereo", "gain"})
    assert statuses(report) == {"test-stereo": "applied", "test-gain": "applied",
                                "test-highpass": "skipped", "test-bitrate": "skipped"}
    # the rest can be added later; the original backup is kept
    original_backup = (install.module_dir / "discord_voice.node.stereopatch.bak").read_bytes()
    report2 = engine.apply(install, sigs)
    assert statuses(report2) == {"test-stereo": "already", "test-gain": "already",
                                 "test-highpass": "applied", "test-bitrate": "applied"}
    assert (install.module_dir / "discord_voice.node.stereopatch.bak").read_bytes() == original_backup
    assert engine.restore(install)
    assert fake.read() == original_backup


def test_unknown_feature_rejected(install, sigs):
    with pytest.raises(ValueError, match="volume"):
        engine.apply(install, sigs, {"volume"})


def test_no_selected_signatures(fake, install, sigs):
    report = engine.apply(install, [], None)
    assert report.outcome == engine.OUTCOME_NO_SIGNATURES and not report.ok


# ------------------------------------------------------------------ unique-match enforcement
def test_ambiguous_signature_aborts_everything(tmp_path):
    fake, inst, sigs = build(tmp_path, copies={"test-bitrate": 2})
    before = fake.read()
    report = engine.apply(inst, sigs)
    assert report.outcome == engine.OUTCOME_SIGNATURE_PROBLEM and not report.ok
    st = statuses(report)
    assert st["test-bitrate"] == "ambiguous"
    assert "2 matches, expected 1" in next(r.detail for r in report.results if r.sig_id == "test-bitrate")
    # the other signatures matched fine but NOTHING was written
    assert fake.read() == before
    assert artifacts(inst) == ["discord_voice.node"]
    assert not report.wrote


def test_no_match_skips_only_that_signature(tmp_path):
    fake, inst, sigs = build(tmp_path, copies={"test-gain": 0})
    original = fake.read()
    report = engine.apply(inst, sigs)
    st = statuses(report)
    assert st["test-gain"] == "no_match"
    assert st["test-stereo"] == st["test-highpass"] == st["test-bitrate"] == "applied"
    assert report.outcome == engine.OUTCOME_PARTIAL and not report.ok and report.wrote
    patched = fake.read()
    assert patched != original
    assert engine.restore(inst) and fake.read() == original


def test_only_no_match_writes_nothing(tmp_path):
    fake, inst, sigs = build(tmp_path, copies={s.id: 0 for s in
                                                [Signature.from_dict(d) for d in mfi.default_signature_dicts()]})
    before = fake.read()
    report = engine.apply(inst, sigs)
    assert report.outcome == engine.OUTCOME_SIGNATURE_PROBLEM
    assert fake.read() == before and artifacts(inst) == ["discord_voice.node"]


def test_expect_matches_two_patches_both(tmp_path):
    fake, inst, sigs = build(tmp_path, copies={"test-stereo": 2})
    sigs = [Signature.from_dict({**d, "expect_matches": 2}) if d["id"] == "test-stereo" else Signature.from_dict(d)
            for d in fake.signature_dicts]
    report = engine.apply(inst, sigs)
    assert report.outcome == engine.OUTCOME_APPLIED
    assert sorted(next(r for r in report.results if r.sig_id == "test-stereo").offsets) == sorted(
        fake.offsets["test-stereo"])
    data = fake.read()
    for off in fake.offsets["test-stereo"]:
        assert data[off + 10] == 0x02


def test_expect_matches_mismatch_is_ambiguous(fake, install):
    d = {**mfi.default_signature_dicts()[0], "expect_matches": 2}
    report = engine.apply(install, [Signature.from_dict(d)])
    assert report.outcome == engine.OUTCOME_SIGNATURE_PROBLEM
    assert statuses(report) == {"test-stereo": "ambiguous"}


def test_partially_patched_is_ambiguous(tmp_path):
    fake, inst, _ = build(tmp_path, copies={"test-stereo": 2})
    sig = Signature.from_dict({**mfi.default_signature_dicts()[0], "expect_matches": 2})
    data = bytearray(fake.read())
    off = fake.offsets["test-stereo"][0]
    data[off + 10], data[off + 11] = 0x02, 0xEB       # patch only one location by hand
    fake.voice_node.write_bytes(bytes(data))
    before = fake.read()
    report = engine.apply(inst, [sig])
    assert statuses(report) == {"test-stereo": "ambiguous"}
    assert "partially patched" in report.results[0].detail
    assert fake.read() == before


def test_overlapping_signatures_are_ambiguous(fake, install):
    base = mfi.default_signature_dicts()[0]
    other = {**base, "id": "overlap", "feature": "gain", "patch": "?? ?? ?? ?? ?? ?? ?? ?? ?? ?? 03 ??"}
    before = fake.read()
    report = engine.apply(install, [Signature.from_dict(base), Signature.from_dict(other)])
    assert report.outcome == engine.OUTCOME_SIGNATURE_PROBLEM
    assert statuses(report) == {"test-stereo": "ambiguous", "overlap": "ambiguous"}
    assert fake.read() == before


def test_patch_on_wildcard_only_bytes_is_detected_as_already(fake, install):
    # pattern leaves byte 2 free (??); the patch sets it to a fixed value
    sig = Signature.from_dict({**mfi.default_signature_dicts()[0], "id": "free",
                               "patch": "?? ?? 77 ?? ?? ?? ?? ?? ?? ?? ?? ??"})
    r1 = engine.apply(install, [sig])
    assert statuses(r1) == {"free": "applied"}
    assert fake.read()[fake.offsets["test-stereo"][0] + 2] == 0x77
    r2 = engine.apply(install, [sig])
    assert statuses(r2) == {"free": "already"} and not r2.wrote


# ------------------------------------------------------------------ restore
def test_restore_round_trip_hash_equality(fake, install, sigs):
    sha_orig = sha(fake.voice_node)
    engine.apply(install, sigs)
    assert sha(fake.voice_node) != sha_orig
    report = engine.restore_report(install)
    assert report.ok and report.outcome == "restored" and report.wrote
    assert sha(fake.voice_node) == sha_orig
    assert engine.restore(install)            # idempotent
    assert sha(fake.voice_node) == sha_orig


def test_restore_without_backup(fake, install):
    rep = engine.restore_report(install)
    assert not rep.ok and rep.outcome == "no_backup"
    assert engine.restore(install) is False


def test_restore_refuses_corrupt_backup(fake, install, sigs):
    engine.apply(install, sigs)
    patched = fake.read()
    bak = install.module_dir / "discord_voice.node.stereopatch.bak"
    bak.write_bytes(bak.read_bytes()[:-1] + b"\x00")
    rep = engine.restore_report(install)
    assert not rep.ok and rep.outcome == "bad_backup"
    assert fake.read() == patched


def test_restore_refuses_stale_backup_after_discord_update(fake, install, sigs):
    engine.apply(install, sigs)
    new_module = mfi.make_module_bytes(seed=999)[0]       # Discord replaced the module in place
    fake.voice_node.write_bytes(new_module)
    rep = engine.restore_report(install)
    assert not rep.ok and rep.outcome == "stale_backup"
    assert fake.read() == new_module                       # never overwritten with an old module


def test_repatch_after_in_place_update_refreshes_backup(fake, install, sigs):
    engine.apply(install, sigs)
    new_module, new_offsets = mfi.make_module_bytes(seed=999)
    fake.voice_node.write_bytes(new_module)
    assert engine.apply(install, sigs).outcome == engine.OUTCOME_APPLIED
    bak = install.module_dir / "discord_voice.node.stereopatch.bak"
    assert bak.read_bytes() == new_module                  # baseline is the NEW original
    assert engine.restore(install) and fake.read() == new_module


# ------------------------------------------------------------------ atomic write / failures
def test_failed_replace_leaves_original_and_no_temp(fake, install, sigs, monkeypatch):
    original = fake.read()
    real_replace = os.replace

    def failing(src, dst):
        if Path(dst).name == "discord_voice.node":
            raise OSError("disk exploded")
        return real_replace(src, dst)

    monkeypatch.setattr(engine.os, "replace", failing)
    report = engine.apply(install, sigs)
    assert report.outcome == engine.OUTCOME_ERROR and "disk exploded" in report.error
    assert fake.read() == original
    assert not any(n.endswith(".tmp") for n in artifacts(install))


def test_crash_while_writing_temp_leaves_original(fake, install, sigs, monkeypatch):
    original = fake.read()
    real_fsync = os.fsync
    state = {"n": 0}

    def flaky(fd):
        state["n"] += 1
        if state["n"] == 3:        # backup=1, manifest=2, module write=3
            raise OSError("power cut")
        return real_fsync(fd)

    monkeypatch.setattr(engine.os, "fsync", flaky)
    report = engine.apply(install, sigs)
    assert report.outcome == engine.OUTCOME_ERROR
    assert fake.read() == original
    assert not any(n.endswith(".tmp") for n in artifacts(install))
    # backup and manifest are valid, so a later run completes normally
    monkeypatch.setattr(engine.os, "fsync", real_fsync)
    assert engine.apply(install, sigs).outcome == engine.OUTCOME_APPLIED


def test_atomic_write_helper(tmp_path):
    target = tmp_path / "f.bin"
    target.write_bytes(b"old")
    engine._atomic_write(target, b"new")
    assert target.read_bytes() == b"new"
    assert [p.name for p in tmp_path.iterdir()] == ["f.bin"]


# ------------------------------------------------------------------ locked file
def test_locked_precheck_reports_cleanly(fake, install, sigs, monkeypatch):
    original = fake.read()

    def locked(path):
        raise PermissionError(13, "The process cannot access the file because it is being used")

    monkeypatch.setattr(engine, "_check_writable", locked)
    report = engine.apply(install, sigs)
    assert report.outcome == engine.OUTCOME_LOCKED and not report.ok
    assert "Close Discord" in report.error
    assert fake.read() == original
    assert artifacts(install) == ["discord_voice.node"]   # nothing written, not even a backup


def test_locked_at_replace_reports_cleanly(fake, install, sigs, monkeypatch):
    original = fake.read()
    real_replace = os.replace

    def locked(src, dst):
        if Path(dst).name == "discord_voice.node":
            raise PermissionError(13, "Access is denied")
        return real_replace(src, dst)

    monkeypatch.setattr(engine.os, "replace", locked)
    report = engine.apply(install, sigs)
    assert report.outcome == engine.OUTCOME_LOCKED
    assert fake.read() == original
    assert not any(n.endswith(".tmp") for n in artifacts(install))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file-sharing semantics")
def test_real_windows_lock_is_reported_not_raised(fake, install, sigs):
    original = fake.read()
    with open(fake.voice_node, "rb"):          # an open handle blocks replace-by-rename
        report = engine.apply(install, sigs)
    assert report.outcome == engine.OUTCOME_LOCKED
    assert report.error and "in use" in report.error
    assert fake.read() == original
    assert not any(n.endswith(".tmp") for n in artifacts(install))
    # once the handle is gone the same call succeeds
    assert engine.apply(install, sigs).outcome == engine.OUTCOME_APPLIED


def test_restore_locked(fake, install, sigs, monkeypatch):
    engine.apply(install, sigs)
    patched = fake.read()
    monkeypatch.setattr(engine, "_check_writable",
                        lambda p: (_ for _ in ()).throw(PermissionError(13, "in use")))
    rep = engine.restore_report(install)
    assert rep.outcome == "locked" and not rep.ok
    assert fake.read() == patched


def test_missing_module_is_an_error_not_a_traceback(fake, install, sigs):
    fake.voice_node.unlink()
    report = engine.apply(install, sigs)
    assert report.outcome == engine.OUTCOME_ERROR and "not found" in report.error
    assert engine.restore_report(install).outcome == "missing"
    assert engine.status(install)["state"] == "missing"


# ------------------------------------------------------------------ status
def test_status_lifecycle(fake, install, sigs):
    st = engine.status(install)
    assert st["state"] == "unknown" and not st["patched"] and not st["backup_present"]
    assert engine.status(install, sigs)["state"] == "original"

    engine.apply(install, sigs)
    st = engine.status(install, sigs)
    assert st["state"] == "patched" and st["patched"]
    assert st["backup_present"] and st["backup_valid"] and st["manifest_present"]
    assert st["sha256"] == sha(fake.voice_node) == st["sha256_patched"]
    assert st["sha256_original"] != st["sha256"]
    assert set(st["signatures"].values()) == {"already"}
    assert engine.status(install)["state"] == "patched"      # manifest alone is enough

    engine.restore(install)
    st = engine.status(install, sigs)
    assert st["state"] == "original" and not st["patched"] and st["backup_present"]
    assert st["sha256"] == st["sha256_original"]


def test_status_partial(fake, install, sigs):
    engine.apply(install, sigs, {"stereo"})
    st = engine.status(install, sigs)
    assert st["state"] == "partial" and not st["patched"]


def test_status_update_needed_after_in_place_replacement(fake, install, sigs):
    engine.apply(install, sigs)
    fake.voice_node.write_bytes(mfi.make_module_bytes(seed=42)[0])
    st = engine.status(install, sigs)
    assert st["state"] == "update_needed" and st["update_needed"] and not st["patched"]
    assert st["needs_repatch"] is True


def test_status_update_needed_when_module_dir_is_replaced(tmp_path):
    fake, inst, sigs = build(tmp_path, module_n=1)
    engine.apply(inst, sigs)
    # Discord update: a brand new module dir (no manifest, no backup) in a new app dir
    fake2 = mfi.build_fake_install(tmp_path / "lad", app_version="1.0.9300", module_n=2, seed=77)
    inst2 = discovery.find_installs(fake2.local_app_data)[0]
    assert inst2.app_version == "1.0.9300"
    for with_sigs in (None, sigs):
        st = engine.status(inst2, with_sigs)
        assert st["state"] == "update_needed" and not st["patched"], with_sigs
    # ...and re-patching it makes it patched again
    assert engine.apply(inst2, sigs).outcome == engine.OUTCOME_APPLIED
    assert engine.status(inst2, sigs)["state"] == "patched"


def test_status_unpatched_fresh_install_is_not_update_needed(fake, install, sigs):
    assert engine.status(install, sigs)["state"] == "original"


# ------------------------------------------------------------------ user_disabled flag
def test_user_disabled_flag_roundtrip(fake, install, sigs):
    assert engine.is_user_disabled(install) is False
    engine.apply(install, sigs)
    assert engine.set_user_disabled(install, True)
    assert engine.is_user_disabled(install) is True
    assert json.loads((install.module_dir / "stereopatch.json").read_text())["user_disabled"] is True
    assert engine.status(install)["user_disabled"] is True
    engine.set_user_disabled(install, False)
    assert engine.is_user_disabled(install) is False


def test_user_disabled_without_manifest_creates_minimal_state(fake, install):
    assert engine.set_user_disabled(install, True)
    assert engine.is_user_disabled(install)
    assert (install.module_dir / "stereopatch.json").is_file()
    assert engine.restore_report(install).outcome == "no_backup"   # minimal manifest is tolerated


def test_user_disabled_survives_module_dir_replacement(tmp_path):
    fake, inst, sigs = build(tmp_path)
    engine.apply(inst, sigs)
    engine.set_user_disabled(inst, True)
    fake2 = mfi.build_fake_install(tmp_path / "lad", app_version="1.0.9300", module_n=2, seed=5)
    inst2 = discovery.find_installs(fake2.local_app_data)[0]
    assert inst2.module_dir != inst.module_dir
    assert engine.is_user_disabled(inst2) is True


def test_apply_preserves_disabled_flag_in_fresh_manifest(fake, install, sigs):
    engine.set_user_disabled(install, True)       # minimal manifest only
    engine.apply(install, sigs)
    assert json.loads((install.module_dir / "stereopatch.json").read_text())["user_disabled"] is True


# ------------------------------------------------------------------ 22 MB end to end
def test_full_size_module_end_to_end(tmp_path):
    import time
    fake, inst, sigs = build(tmp_path, size=22 * 1024 * 1024)
    original = fake.read()
    t0 = time.perf_counter()
    report = engine.apply(inst, sigs)
    elapsed = time.perf_counter() - t0
    assert report.outcome == engine.OUTCOME_APPLIED
    assert {r.sig_id: r.offsets for r in report.results} == fake.offsets
    assert engine.restore(inst) and fake.read() == original
    assert elapsed < 10, elapsed
