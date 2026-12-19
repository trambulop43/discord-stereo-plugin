"""The index.js hook: pure text edits, the generated JS itself (run in Node), and the engine
integration (backup / restore / status / purge). Everything runs on temp dirs."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import make_fake_install as mfi
from stereopatch import app, discovery, engine, jspatches
from stereopatch.signatures import Signature

STOCK = mfi.FAKE_INDEX_JS
ALL_JS = jspatches.JS_PATCHES
STEREO, BITRATE = "js-stereo-channels", "js-bitrate-target"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


def sha(path: Path) -> str:
    return engine.sha256_file(path)


def hook(ids, tdir="C:\\Users\\x\\AppData\\Roaming\\StereoPatch"):
    return jspatches.render_hook(set(ids), tdir)


def patched_text(ids, tdir="C:\\t"):
    results, new = jspatches.plan(STOCK, list(ids), tdir)
    assert new is not None, results
    return new


# =====================================================================  pure text
def test_hook_is_one_line_between_markers():
    h = hook([STEREO, BITRATE])
    assert "\n" not in h
    assert h.count(jspatches.BEGIN) == 1 and h.count(jspatches.END) == 1
    assert h.startswith("setTransportOptions: (options) => instance.setTransportOptions(")
    assert h.endswith("),")


@pytest.mark.parametrize("ids", [[STEREO], [BITRATE], [STEREO, BITRATE]])
def test_unhook_restores_the_original_byte_for_byte(ids):
    text = patched_text(ids)
    assert text != STOCK and jspatches.unhook(text) == STOCK
    assert jspatches.unhook(STOCK) == STOCK            # idempotent on a clean file


def test_only_one_line_changes():
    new = patched_text([STEREO])
    a, b = STOCK.splitlines(), new.splitlines()
    assert len(a) == len(b)
    assert [i for i, (x, y) in enumerate(zip(a, b)) if x != y] == [
        next(i for i, x in enumerate(a) if "setTransportOptions" in x)]


def test_plan_reports_applied_then_already():
    results, new = jspatches.plan(STOCK, [STEREO], "C:\\t")
    assert results[STEREO][0] == "applied" and new
    results2, new2 = jspatches.plan(new, [STEREO], "C:\\t")
    assert results2[STEREO][0] == "already" and new2 is None


def test_modules_accumulate_and_order_does_not_matter():
    first = patched_text([STEREO])
    results, both = jspatches.plan(first, [STEREO, BITRATE], "C:\\t")
    assert results[STEREO][0] == "already" and results[BITRATE][0] == "applied"
    assert jspatches.module_ids(both) == {STEREO, BITRATE}
    assert both == patched_text([BITRATE, STEREO])      # same text whatever the order


def test_missing_and_duplicate_anchor_and_damaged_markers():
    r, new = jspatches.plan("nothing to see here", [STEREO], "C:\\t")
    assert r[STEREO][0] == "no_match" and new is None
    r, new = jspatches.plan(STOCK + "\n" + STOCK, [STEREO], "C:\\t")
    assert r[STEREO][0] == "ambiguous" and new is None
    damaged = patched_text([STEREO]).replace(jspatches.END, "")
    r, new = jspatches.plan(damaged, [STEREO], "C:\\t")
    assert r[STEREO][0] == "ambiguous" and "damaged" in r[STEREO][1] and new is None


def test_crlf_files_round_trip():
    crlf = STOCK.replace("\n", "\r\n")
    new = jspatches.plan(crlf, [STEREO], "C:\\t")[1]
    assert new is not None and jspatches.unhook(new) == crlf


def test_unknown_module_ids_inside_a_hook_are_ignored():
    text = patched_text([STEREO]).replace("stereopatch:mod js-stereo-channels",
                                          "stereopatch:mod js-from-the-future")
    assert jspatches.module_ids(text) == frozenset()


def test_js_patches_duck_type_as_signatures_for_selection():
    sel = engine.select_signatures(ALL_JS, None, None)
    assert [p.id for p in sel] == [STEREO]                           # default set
    assert [p.id for p in engine.select_signatures(ALL_JS, {"bitrate"}, None)] == [BITRATE]
    assert [p.id for p in engine.select_signatures(ALL_JS, None, {BITRATE})] == [BITRATE]
    with pytest.raises(ValueError, match="js-nope"):
        engine.normalize_only("js-nope", ALL_JS)


# =====================================================================  the JS itself (node)
HARNESS = r"""
const fs = require('fs');
const [file, optsJson] = process.argv.slice(2);
const mod = require(file);
const seen = [];
const wrapped = mod.bindConnectionInstance({ setTransportOptions: (o) => { seen.push(o); return 'native-result'; },
                                             destroy: () => 'd', setSelfMute: () => 'm' });
const raw = optsJson === 'undefined' ? undefined : JSON.parse(optsJson);
const input = raw;
const before = JSON.stringify(input);
const ret = wrapped.setTransportOptions(input);
process.stdout.write(JSON.stringify({ ret, seen, inputUnchanged: JSON.stringify(input) === before,
                                      sameObject: seen[0] === input }));
"""


def run_js(tmp_path: Path, text: str, opts: str) -> dict:
    d = tmp_path / "js"
    d.mkdir(exist_ok=True)
    (d / "index.js").write_text(text, encoding="utf-8", newline="\n")
    (d / "harness.js").write_text(HARNESS, encoding="utf-8")
    out = subprocess.run([NODE, str(d / "harness.js"), str(d / "index.js"), opts],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@needs_node
def test_stock_index_js_is_valid_and_untouched(tmp_path):
    res = run_js(tmp_path, STOCK, '{"audioEncoder":{"channels":1}}')
    assert res["ret"] == "native-result" and res["sameObject"] is True


@needs_node
def test_stereo_module_sets_two_channels_without_mutating_the_input(tmp_path):
    opts = '{"audioEncoder":{"type":120,"freq":48000,"pacsize":960,"channels":1,"rate":64000},"fec":true}'
    res = run_js(tmp_path, patched_text([STEREO]), opts)
    sent = res["seen"][0]
    assert res["ret"] == "native-result"
    assert sent["audioEncoder"] == {"type": 120, "freq": 48000, "pacsize": 960, "channels": 2, "rate": 64000}
    assert sent["fec"] is True                    # nothing else is touched
    assert res["inputUnchanged"] is True and res["sameObject"] is False


@needs_node
@pytest.mark.parametrize("opts", ["null", "undefined", "5", '"text"', "[1,2]", "{}", '{"audioEncoder":null}'])
def test_unexpected_options_pass_through_unchanged(tmp_path, opts):
    res = run_js(tmp_path, patched_text([STEREO, BITRATE]), opts)
    assert res["ret"] == "native-result" and len(res["seen"]) == 1
    expected = None if opts in ("undefined",) else json.loads(opts)
    got = res["seen"][0] if res["seen"] else None
    assert got == expected or (expected is None and got is None)


@needs_node
def test_bitrate_module_only_ever_raises(tmp_path):
    text = patched_text([BITRATE])
    low = run_js(tmp_path, text, '{"encodingVoiceBitRate":64000}')["seen"][0]
    high = run_js(tmp_path, text, '{"encodingVoiceBitRate":384000}')["seen"][0]
    absent = run_js(tmp_path, text, '{"audioEncoder":{"rate":64000}}')["seen"][0]
    assert low["encodingVoiceBitRate"] == jspatches.BITRATE_TARGET
    assert high["encodingVoiceBitRate"] == 384000
    assert "encodingVoiceBitRate" not in absent and absent["audioEncoder"]["rate"] == 64000


@needs_node
def test_a_throwing_options_object_never_breaks_the_call(tmp_path):
    d = tmp_path / "throw"
    d.mkdir()
    (d / "index.js").write_text(patched_text([STEREO, BITRATE]), encoding="utf-8", newline="\n")
    script = r"""
const m = require(process.argv[2]);
const seen = [];
const w = m.bindConnectionInstance({ setTransportOptions: (o) => { seen.push(o); return 1; } });
const evil = { get audioEncoder() { throw new Error('boom'); } };
process.stdout.write(JSON.stringify({ ret: w.setTransportOptions(evil), same: seen[0] === evil }));
"""
    (d / "t.js").write_text(script, encoding="utf-8")
    out = subprocess.run([NODE, str(d / "t.js"), str(d / "index.js")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == {"ret": 1, "same": True}


@needs_node
def test_trace_is_off_without_the_flag_file_and_logs_with_it(tmp_path):
    tdir = tmp_path / "StereoPatch With Spaces"
    tdir.mkdir()
    text = jspatches.plan(STOCK, [STEREO, BITRATE], tdir)[1]
    opts = '{"audioEncoder":{"channels":1,"rate":64000},"encodingVoiceBitRate":64000,"fec":true,"secret":"x"}'
    run_js(tmp_path, text, opts)
    assert not (tdir / jspatches.TRACE_LOG).exists()                 # no flag, no file
    (tdir / jspatches.TRACE_FLAG).write_text("on")
    run_js(tmp_path, text, opts)
    lines = (tdir / jspatches.TRACE_LOG).read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[0])
    assert rec["before"]["audioEncoder"]["channels"] == 1 and rec["after"]["audioEncoder"]["channels"] == 2
    assert rec["before"]["encodingVoiceBitRate"] == 64000 and rec["after"]["encodingVoiceBitRate"] == 256000
    assert "secret" in rec["before"]["keys"] and "x" not in json.dumps(rec["after"])   # key names only, no values


@needs_node
def test_trace_log_is_capped(tmp_path):
    tdir = tmp_path / "t"
    tdir.mkdir()
    (tdir / jspatches.TRACE_FLAG).write_text("on")
    log = tdir / jspatches.TRACE_LOG
    log.write_bytes(b"x" * jspatches.TRACE_MAX_BYTES)
    run_js(tmp_path, jspatches.plan(STOCK, [STEREO], tdir)[1], '{"audioEncoder":{"channels":1}}')
    assert log.stat().st_size == jspatches.TRACE_MAX_BYTES


@needs_node
def test_trace_dir_with_backslashes_is_a_valid_js_string(tmp_path):
    res = run_js(tmp_path, patched_text([STEREO], ), '{"audioEncoder":{"channels":1}}')
    assert res["seen"][0]["audioEncoder"]["channels"] == 2


# =====================================================================  engine integration
@pytest.fixture
def parts(fake, install, sigs):
    return fake, install, sigs


def apply_all(install, sigs, **kw):
    return engine.apply(install, sigs, js_patches=ALL_JS, **kw)


def js_results(report):
    return {r.sig_id: r.status for r in report.results if r.sig_id.startswith("js-")}


def test_apply_patches_node_and_hooks_index_js(parts):
    fake, install, sigs = parts
    node0, js0 = fake.read(), fake.index_js.read_bytes()
    rep = apply_all(install, sigs)
    assert rep.outcome == "applied" and rep.wrote
    assert js_results(rep) == {STEREO: "applied", BITRATE: "skipped"}
    assert fake.read() != node0
    hooked = fake.index_js.read_text(encoding="utf-8")
    assert jspatches.module_ids(hooked) == {STEREO}
    assert engine.js_backup_path(install).read_bytes() == js0
    man = json.loads(engine.js_manifest_path(install).read_text())
    assert man["sha256_original"] == engine.sha256_bytes(js0) and man["modules"] == [STEREO]
    assert man["sha256_patched"] == sha(fake.index_js)


def test_plan_and_dry_run_write_nothing(parts):
    fake, install, sigs = parts
    node0, js0 = fake.read(), fake.index_js.read_bytes()
    rep = engine.plan(install, sigs, js_patches=ALL_JS)
    assert rep.outcome == "applied" and js_results(rep)[STEREO] == "applied" and not rep.wrote
    rep = apply_all(install, sigs, dry_run=True)
    assert not rep.wrote and fake.read() == node0 and fake.index_js.read_bytes() == js0
    assert not engine.js_backup_path(install).exists() and not engine.js_manifest_path(install).exists()


def test_second_run_is_a_noop(parts):
    fake, install, sigs = parts
    apply_all(install, sigs)
    node1, js1 = fake.read(), fake.index_js.read_bytes()
    rep = apply_all(install, sigs)
    assert rep.outcome == "already" and not rep.wrote
    assert js_results(rep)[STEREO] == "already"
    assert fake.read() == node1 and fake.index_js.read_bytes() == js1


def test_restore_returns_both_files_byte_identical(parts):
    fake, install, sigs = parts
    node0, js0 = fake.read(), fake.index_js.read_bytes()
    apply_all(install, sigs)
    rep = engine.restore_report(install)
    assert rep.ok and rep.outcome == "restored" and "index.js restored" in rep.detail
    assert fake.read() == node0 and fake.index_js.read_bytes() == js0
    again = engine.restore_report(install)             # a second restore changes nothing
    assert again.ok and fake.index_js.read_bytes() == js0


def test_adding_bitrate_later_extends_the_hook_and_keeps_the_original_backup(parts):
    fake, install, sigs = parts
    js0 = fake.index_js.read_bytes()
    apply_all(install, sigs)
    rep = apply_all(install, sigs, features={"bitrate"})
    assert js_results(rep)[BITRATE] == "applied"
    assert jspatches.module_ids(fake.index_js.read_text(encoding="utf-8")) == {STEREO, BITRATE}
    assert engine.js_backup_path(install).read_bytes() == js0           # still the true original
    man = json.loads(engine.js_manifest_path(install).read_text())
    assert man["modules"] == [BITRATE, STEREO] or sorted(man["modules"]) == sorted([STEREO, BITRATE])
    assert len(man["sha256_patched_history"]) == 2
    engine.restore_report(install)
    assert fake.index_js.read_bytes() == js0


def test_only_a_js_id_leaves_the_node_alone(parts):
    fake, install, sigs = parts
    node0 = fake.read()
    rep = apply_all(install, sigs, only=[STEREO])
    assert rep.outcome == "applied" and rep.wrote
    assert fake.read() == node0 and rep.sha_after == rep.sha_before
    assert jspatches.module_ids(fake.index_js.read_text(encoding="utf-8")) == {STEREO}
    assert not engine.backup_path(install).exists()                    # no native backup needed
    restored = engine.restore_report(install)
    assert restored.outcome == "no_backup"                             # native has nothing to restore...
    assert jspatches.unhook(fake.index_js.read_text(encoding="utf-8")) == fake.index_js.read_text(encoding="utf-8")


def test_missing_anchor_still_patches_the_node_and_reports_partial(parts):
    fake, install, sigs = parts
    fake.index_js.write_text("module.exports = {};\n", encoding="utf-8")
    rep = apply_all(install, sigs)
    assert rep.outcome == "partial" and rep.wrote
    assert js_results(rep)[STEREO] == "no_match"
    assert engine.status(install, sigs, ALL_JS)["state"] == "partial"


def test_missing_index_js_is_a_no_match_not_a_crash(parts):
    fake, install, sigs = parts
    fake.index_js.unlink()
    rep = apply_all(install, sigs)
    assert rep.outcome == "partial" and js_results(rep)[STEREO] == "no_match"
    assert "not found" in next(r.detail for r in rep.results if r.sig_id == STEREO)


def test_non_utf8_index_js_is_a_no_match(parts):
    fake, install, sigs = parts
    fake.index_js.write_bytes(b"\xff\xfe\x00bad")
    rep = apply_all(install, sigs)
    assert js_results(rep)[STEREO] == "no_match"


def test_hook_is_not_written_alone_when_no_native_signature_matches(parts):
    fake, install, sigs = parts
    fake.voice_node.write_bytes(b"\x00" * 4096)                         # nothing matches
    js0 = fake.index_js.read_bytes()
    rep = apply_all(install, sigs)
    assert rep.outcome == engine.OUTCOME_SIGNATURE_PROBLEM and not rep.wrote
    assert js_results(rep)[STEREO] == "skipped" and "native signature" in next(
        r.detail for r in rep.results if r.sig_id == STEREO)
    assert fake.index_js.read_bytes() == js0 and not engine.js_backup_path(install).exists()


def test_ambiguous_index_js_aborts_everything(parts):
    fake, install, sigs = parts
    fake.index_js.write_text(STOCK + STOCK, encoding="utf-8")
    node0 = fake.read()
    rep = apply_all(install, sigs)
    assert rep.outcome == engine.OUTCOME_SIGNATURE_PROBLEM and fake.read() == node0


def test_backup_is_rebuilt_from_the_unhooked_text_when_the_manifest_is_lost(parts):
    fake, install, sigs = parts
    js0 = fake.index_js.read_bytes()
    apply_all(install, sigs)
    engine.js_manifest_path(install).unlink()
    engine.js_backup_path(install).unlink()
    apply_all(install, sigs, features={"bitrate"})
    assert engine.js_backup_path(install).read_bytes() == js0           # not the hooked file
    engine.restore_report(install)
    assert fake.index_js.read_bytes() == js0


def test_restore_falls_back_to_cutting_the_hook_out(parts):
    fake, install, sigs = parts
    js0 = fake.index_js.read_bytes()
    apply_all(install, sigs)
    engine.js_backup_path(install).write_bytes(b"corrupted")
    rep = engine.restore_report(install)
    assert rep.ok and fake.index_js.read_bytes() == js0


def test_restore_when_only_index_js_was_replaced_by_an_update(parts):
    fake, install, sigs = parts
    apply_all(install, sigs)
    newer = STOCK + "// a newer Discord build\n"
    fake.index_js.write_text(newer, encoding="utf-8", newline="\n")     # fresh, unhooked file
    rep = engine.restore_report(install)
    assert fake.index_js.read_text(encoding="utf-8") == newer           # never overwritten with the old backup
    assert rep.ok


def test_locked_index_js_reports_cleanly_after_the_native_patch(parts, monkeypatch):
    fake, install, sigs = parts
    real = engine._check_writable

    def locked_for_js(path):
        if Path(path).name == "index.js":
            raise PermissionError(13, "in use")
        return real(path)

    monkeypatch.setattr(engine, "_check_writable", locked_for_js)
    js0 = fake.index_js.read_bytes()
    rep = apply_all(install, sigs)
    assert rep.outcome == engine.OUTCOME_LOCKED and rep.wrote            # native part did land
    assert "native module WAS patched" in rep.error
    assert fake.index_js.read_bytes() == js0
    monkeypatch.setattr(engine, "_check_writable", real)
    again = apply_all(install, sigs)                                     # a retry finishes the job
    assert again.outcome == "applied" and js_results(again)[STEREO] == "applied"


def test_failed_replace_leaves_index_js_and_no_temp_file(parts, monkeypatch):
    fake, install, sigs = parts
    real_replace = os.replace

    def failing(src, dst):
        if Path(dst).name == "index.js":
            raise OSError("disk full")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", failing)
    js0 = fake.index_js.read_bytes()
    rep = apply_all(install, sigs)
    assert rep.outcome == engine.OUTCOME_ERROR
    assert fake.index_js.read_bytes() == js0
    assert not list(fake.module_dir.glob("*.tmp"))


def test_status_tracks_the_hook(parts):
    fake, install, sigs = parts
    st = engine.status(install, sigs, ALL_JS)
    assert st["state"] == "original" and st["js"]["hooked"] is False
    apply_all(install, sigs)
    st = engine.status(install, sigs, ALL_JS)
    assert st["state"] == "patched" and st["patched"]
    assert st["js"]["hooked"] and st["js"]["modules"] == [STEREO] and st["js"]["backup_valid"]
    assert st["signatures"][STEREO] == "already" and st["signatures"][BITRATE] == "skipped"
    engine.restore_report(install)
    assert engine.status(install, sigs, ALL_JS)["state"] == "original"


def test_native_patched_but_hook_missing_is_partial(parts):
    fake, install, sigs = parts
    engine.apply(install, sigs)                                          # an older tool version: node only
    st = engine.status(install, sigs, ALL_JS)
    assert st["state"] == "partial" and not st["patched"]
    apply_all(install, sigs)
    assert engine.status(install, sigs, ALL_JS)["state"] == "patched"


def test_update_needed_is_not_hidden_by_a_leftover_hook(parts):
    fake, install, sigs = parts
    apply_all(install, sigs)
    newer, _ = mfi.make_module_bytes(seed=4321)                          # a different build of the node
    fake.voice_node.write_bytes(newer)                                   # Discord swapped it in place
    assert engine.status(install, sigs, ALL_JS)["state"] == "update_needed"


def test_purge_refuses_while_hooked_and_cleans_up_afterwards(parts):
    fake, install, sigs = parts
    apply_all(install, sigs)
    with pytest.raises(ValueError):
        engine.purge(install)
    engine.restore_report(install)
    removed = {p.name for p in engine.purge(install)}
    assert {"index.js.stereopatch.bak", "stereopatch.js.json"} <= removed
    assert fake.index_js.is_file() and not engine.js_backup_path(install).exists()


# =====================================================================  app layer
def inst_of(env_install):
    return discovery.find_installs(env_install.local_app_data)[0]


def test_app_patch_restore_round_trip_and_license_features(env_install, fake_gate):
    inst = inst_of(env_install)
    js0, node0 = env_install.index_js.read_bytes(), env_install.read()
    rep = app.run_patch(inst, ["stereo"])
    assert rep.outcome == "applied" and js_results(rep)[STEREO] == "applied"
    assert "stereo" in set(fake_gate.calls[1:])
    assert app.get_status(inst)["js"]["modules"] == [STEREO]
    assert app.run_restore_report(inst).ok
    assert env_install.index_js.read_bytes() == js0 and env_install.read() == node0


def test_a_js_only_selection_is_license_checked_for_its_feature(env_install, fake_gate):
    inst = inst_of(env_install)
    rep = app.run_patch(inst, None, only=BITRATE)
    assert rep.outcome == "applied" and js_results(rep) == {STEREO: "skipped", BITRATE: "applied"}
    assert "bitrate" in set(fake_gate.calls[1:])


def test_app_restore_of_a_js_only_patch_is_clean(env_install, fake_gate):
    inst = inst_of(env_install)
    js0 = env_install.index_js.read_bytes()
    app.run_patch(inst, None, only=STEREO)
    rep = app.run_restore_report(inst)
    assert rep.ok and env_install.index_js.read_bytes() == js0
    assert app.is_user_disabled(inst)


def test_restore_of_a_patched_node_without_backup_stays_an_error_even_if_the_hook_goes(env_install, fake_gate):
    inst = inst_of(env_install)
    app.run_patch(inst, None)
    engine.backup_path(inst).unlink()
    rep = app.run_restore_report(inst)
    assert not rep.ok and rep.outcome == "no_backup"
    assert "stereopatch:begin" not in env_install.index_js.read_text(encoding="utf-8")   # the hook did go


def test_packaged_patches_are_well_formed():
    ids = [p.id for p in ALL_JS]
    assert len(ids) == len(set(ids))
    for p in ALL_JS:
        assert p.feature in ("stereo", "bitrate") and "\n" not in p.snippet and "*/" not in p.snippet
        assert p.status in ("unverified", "verified")
    assert next(p for p in ALL_JS if p.id == STEREO).default is True
    assert next(p for p in ALL_JS if p.id == BITRATE).default is False


@needs_node
def test_class_instances_are_not_copied_into_plain_objects(tmp_path):
    d = tmp_path / "cls"
    d.mkdir()
    (d / "index.js").write_text(patched_text([STEREO, BITRATE]), encoding="utf-8", newline="\n")
    script = r"""
const m = require(process.argv[2]);
const seen = [];
const w = m.bindConnectionInstance({ setTransportOptions: (o) => { seen.push(o); } });
class Opts { constructor() { this.audioEncoder = { channels: 1 }; } method() { return 1; } }
const o = new Opts();
w.setTransportOptions(o);
const bare = Object.create(null); bare.audioEncoder = { channels: 1 };
w.setTransportOptions(bare);
process.stdout.write(JSON.stringify({ same: seen[0] === o, hasMethod: typeof seen[0].method,
                                      channels: seen[0].audioEncoder.channels,
                                      nullProtoChannels: seen[1].audioEncoder.channels }));
"""
    (d / "t.js").write_text(script, encoding="utf-8")
    out = subprocess.run([NODE, str(d / "t.js"), str(d / "index.js")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["same"] is True and res["hasMethod"] == "function" and res["channels"] == 1   # untouched
    assert res["nullProtoChannels"] == 2                                                      # plain enough: edited
