import hashlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

import make_fake_install as mfi
from stereopatch import cli, engine

ROOT = Path(__file__).resolve().parents[1]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def run_json(capsys, *argv):
    code, out, err = run(capsys, *argv, "--json")
    return code, json.loads(out), err


# ------------------------------------------------------------------ scan / status
def test_scan_text_and_json(env_install, capsys):
    code, out, _ = run(capsys, "scan")
    assert code == 0 and "[Stable 1.0.9274]" in out and "discord_voice.node" in out
    code, data, _ = run_json(capsys, "scan")
    assert code == 0 and data["ok"] is True
    [inst] = data["installs"]
    assert inst["channel"] == "Stable" and inst["voice_node"].endswith("discord_voice.node")


def test_json_flag_works_before_and_after_the_subcommand(env_install, capsys):
    for argv in (["--json", "scan"], ["scan", "--json"]):
        code, out, _ = run(capsys, *argv)
        assert code == 0 and json.loads(out)["ok"] is True


def test_no_installs_exit_2(capsys):
    code, out, err = run(capsys, "scan")
    assert code == 2 and "no Discord" in err
    code, data, _ = run_json(capsys, "scan")
    assert code == 2 and data == {"ok": False, "exit_code": 2, "installs": [],
                                  "error": "no Discord installation with a voice module found"}
    for cmd in ("status", "patch", "restore"):
        assert run(capsys, cmd)[0] == 2


def test_channel_filter(env_install, capsys):
    mfi.build_fake_install(env_install.local_app_data, channel="PTB", app_version="1.0.1")
    code, data, _ = run_json(capsys, "scan")
    assert [i["channel"] for i in data["installs"]] == ["Stable", "PTB"]
    code, data, _ = run_json(capsys, "scan", "--channel", "ptb")
    assert [i["channel"] for i in data["installs"]] == ["PTB"]
    assert run(capsys, "scan", "--channel", "Canary")[0] == 2


def test_status_json(env_install, fake_gate, capsys):
    code, data, _ = run_json(capsys, "status")
    [st] = data["installs"]
    assert code == 0 and st["state"] == "original" and st["user_disabled"] is False
    run(capsys, "patch")
    code, data, _ = run_json(capsys, "status")
    [st] = data["installs"]
    assert st["state"] == "patched" and st["backup_present"] and st["backup_valid"]
    code, out, _ = run(capsys, "status")
    assert "patched" in out and "test-stereo: already" in out


# ------------------------------------------------------------------ patch / restore
def test_patch_dry_run_json_writes_nothing(env_install, fake_gate, capsys):
    before = env_install.read()
    code, data, _ = run_json(capsys, "patch", "--dry-run")
    assert code == 0 and data["ok"] and data["dry_run"] is True
    [rep] = data["reports"]
    assert rep["outcome"] == "applied" and rep["wrote"] is False and rep["backup"] is None
    assert {r["id"]: r["status"] for r in rep["results"]} == {
        "test-stereo": "applied", "test-highpass": "applied",
        "test-bitrate": "applied", "test-gain": "applied",
        "js-stereo-channels": "applied", "js-bitrate-target": "skipped"}
    assert env_install.read() == before
    assert sorted(p.name for p in env_install.module_dir.iterdir()) == ["discord_voice.node", "index.js"]


def test_patch_restore_cycle_and_idempotency(env_install, fake_gate, capsys):
    original = sha(env_install.voice_node)
    code, data, _ = run_json(capsys, "patch")
    assert code == 0 and data["reports"][0]["outcome"] == "applied" and data["reports"][0]["wrote"]
    patched = sha(env_install.voice_node)
    assert patched != original

    code, data, _ = run_json(capsys, "patch")                       # second run
    assert code == 0 and data["reports"][0]["outcome"] == "already" and not data["reports"][0]["wrote"]
    assert sha(env_install.voice_node) == patched

    code, data, _ = run_json(capsys, "restore")
    assert code == 0 and data["reports"][0]["outcome"] == "restored"
    assert sha(env_install.voice_node) == original

    code, data, _ = run_json(capsys, "status")
    st = data["installs"][0]
    assert st["state"] == "original" and st["user_disabled"] is True   # restore keeps it off


def test_patch_human_output(env_install, fake_gate, capsys):
    code, out, err = run(capsys, "patch", "--features", "stereo")
    assert code == 0 and "applied" in out and "test-stereo: applied @ 0x" in out
    assert "test-gain: skipped" in out and err == ""


def test_features_flag(env_install, fake_gate, capsys):
    code, data, _ = run_json(capsys, "patch", "--features", "stereo,highpass")
    st = {r["id"]: r["status"] for r in data["reports"][0]["results"]}
    assert code == 0 and st["test-stereo"] == st["test-highpass"] == "applied"
    assert st["test-bitrate"] == st["test-gain"] == "skipped"
    code, _, err = run(capsys, "patch", "--features", "volume")
    assert code == 1 and "unknown feature" in err
    code, data, _ = run_json(capsys, "patch", "--features", "all")
    # "all" = the default set: the opt-in js-bitrate-target stays skipped
    st = {r["id"]: r["status"] for r in data["reports"][0]["results"]}
    assert code == 0 and st.pop("js-bitrate-target") == "skipped"
    assert set(st.values()) == {"already", "applied"}


def test_patch_clears_disabled_flag_and_restore_sets_it(env_install, fake_gate, capsys):
    run(capsys, "patch")
    run(capsys, "restore")
    assert engine.is_user_disabled(_install()) is True
    run(capsys, "patch")
    assert engine.is_user_disabled(_install()) is False


def _install():
    from stereopatch import app
    return app.list_installs()[0]


def test_restore_with_nothing_patched(env_install, capsys):
    code, data, _ = run_json(capsys, "restore")
    assert code == 0 and data["reports"][0]["outcome"] == "nothing_to_restore"


def test_restore_needs_no_gate(env_install, fake_gate, capsys):
    run(capsys, "patch")
    fake_gate.calls.clear()
    sys.modules["stereopatch.gate"] = None
    assert run(capsys, "restore")[0] == 0
    assert fake_gate.calls == []


# ------------------------------------------------------------------ exit codes
def test_exit_3_without_license(env_install, fake_gate, capsys):
    fake_gate.fail = "license expired"
    before = env_install.read()
    code, data, _ = run_json(capsys, "patch")
    assert code == 3 and data["ok"] is False and "license expired" in data["error"]
    assert env_install.read() == before
    code, _, err = run(capsys, "patch")
    assert code == 3 and "license expired" in err


def test_exit_3_when_gate_missing(env_install, capsys):
    sys.modules["stereopatch.gate"] = None
    before = env_install.read()
    assert run(capsys, "patch")[0] == 3
    assert env_install.read() == before
    # read-only commands never need the gate
    assert run(capsys, "scan")[0] == 0 and run(capsys, "status")[0] == 0
    assert run(capsys, "restore")[0] == 0


def test_exit_4_ambiguous_signature(tmp_path, monkeypatch, fake_gate, capsys):
    fake = mfi.build_fake_install(tmp_path / "lad2", copies={"test-gain": 3})
    monkeypatch.setenv("LOCALAPPDATA", str(fake.local_app_data))
    d = tmp_path / "sigs2"
    mfi.write_signature_files(d)
    from stereopatch import signatures
    monkeypatch.setattr(signatures, "default_signature_dir", lambda: d)
    before = fake.read()
    code, data, _ = run_json(capsys, "patch")
    assert code == 4 and data["reports"][0]["outcome"] == "signature_problem"
    assert fake.read() == before


def test_exit_4_no_match_and_partial(env_install, fake_gate, monkeypatch, capsys):
    env_install.voice_node.write_bytes(b"\x01" * 100_000)
    assert run(capsys, "patch")[0] == 4
    # one signature missing from the build: others are applied, exit 4 flags the problem
    fake = mfi.build_fake_install(env_install.local_app_data.parent / "lad3", copies={"test-gain": 0})
    monkeypatch.setenv("LOCALAPPDATA", str(fake.local_app_data))
    code, data, _ = run_json(capsys, "patch")
    assert code == 4 and data["reports"][0]["outcome"] == "partial"


def test_exit_4_on_broken_signature_file(env_install, sig_dir, fake_gate, capsys):
    (sig_dir / "bad.json").write_text("{not json")
    code, _, err = run(capsys, "patch")
    assert code == 4 and "signature problem" in err and "bad.json" in err


def test_exit_5_when_discord_holds_the_module(env_install, fake_gate, procs, monkeypatch, capsys):
    procs.processes = [("Discord.exe", 100)]
    before = env_install.read()

    def locked(path):
        if procs.processes:
            raise PermissionError(13, "in use")

    monkeypatch.setattr(engine, "_check_writable", locked)
    code, out, err = run(capsys, "patch")
    assert code == 5 and "--yes" in err and "PIDs [100]" in err
    assert procs.kill_calls == [] and env_install.read() == before      # nothing killed, nothing written

    code, data, _ = run_json(capsys, "patch")
    assert code == 5 and data["reports"][0]["outcome"] == "locked"

    # with consent (--yes) Discord is closed and the patch goes through
    code, data, _ = run_json(capsys, "patch", "--yes")
    assert code == 0 and procs.processes == [] and len(procs.kill_calls) == 1
    assert env_install.read() != before


def test_exit_5_on_restore_when_locked(env_install, fake_gate, procs, monkeypatch, capsys):
    run(capsys, "patch")
    patched = env_install.read()
    procs.processes = [("Discord.exe", 100)]
    monkeypatch.setattr(engine, "_check_writable",
                        lambda p: (_ for _ in ()).throw(PermissionError(13, "in use")))
    code, out, err = run(capsys, "restore")
    assert code == 5 and env_install.read() == patched and procs.kill_calls == []


def test_restore_yes_closes_discord(env_install, fake_gate, procs, capsys):
    original = env_install.read()
    run(capsys, "patch")
    procs.processes = [("Discord.exe", 100)]
    code, _, _ = run(capsys, "restore", "--yes")
    assert code == 0 and procs.processes == [] and env_install.read() == original


def test_dry_run_never_closes_discord(env_install, fake_gate, procs, capsys):
    procs.processes = [("Discord.exe", 100)]
    assert run(capsys, "patch", "--dry-run", "--yes")[0] == 0
    assert procs.kill_calls == []


def test_silent_prints_nothing_on_stdout(env_install, fake_gate, procs, capsys):
    for argv in (["patch", "--silent"], ["scan", "--silent"], ["--silent", "status"],
                 ["restore", "--silent", "--yes"]):
        code, out, err = run(capsys, *argv)
        assert code == 0 and out == "" and err == "", argv


def test_silent_still_reports_errors_on_stderr(fake_gate, capsys):
    code, out, err = run(capsys, "scan", "--silent")
    assert code == 2 and out == "" and "no Discord" in err


# ------------------------------------------------------------------ parser behaviour
def test_usage_errors_exit_1_not_2(capsys):
    assert run(capsys)[0] == 1                       # no command
    assert run(capsys, "bogus")[0] == 1
    assert run(capsys, "patch", "--nope")[0] == 1


def test_help_and_version_exit_0(capsys):
    assert run(capsys, "--help")[0] == 0
    assert run(capsys, "patch", "--help")[0] == 0
    code, out, _ = run(capsys, "--version")
    assert code == 0 and "stereopatch" in out


def test_extension_module_names_match_contract():
    assert cli.EXTENSION_MODULES == ["cli_license", "cli_trace", "selfinstall", "gui.cli_hook"]


def test_missing_extensions_are_silently_skipped(env_install, capsys):
    code, out, err = run(capsys, "scan")
    assert code == 0 and err == ""


def _fake_ext(monkeypatch, name, register):
    mod = types.ModuleType("stereopatch." + name)
    if register is not None:
        mod.register = register
    monkeypatch.setitem(sys.modules, "stereopatch." + name, mod)


def test_extensions_can_add_subcommands(monkeypatch, capsys):
    def register(sub):
        p = sub.add_parser("hello", help="test extension")
        p.add_argument("--n", type=int, default=7)
        p.set_defaults(func=lambda args: args.n)

    _fake_ext(monkeypatch, "fakeext", register)
    _fake_ext(monkeypatch, "noregister", None)

    def boom(sub):
        raise RuntimeError("bad extension")

    _fake_ext(monkeypatch, "boom", boom)
    monkeypatch.setattr(cli, "EXTENSION_MODULES",
                        ["does_not_exist", "boom", "noregister", "fakeext", "gui.also_missing"])
    assert cli.main(["hello"]) == 7
    assert cli.main(["hello", "--n", "3"]) == 3
    # core commands still work next to a broken extension
    assert cli.main(["scan"]) == 2


def test_extension_license_errors_map_to_exit_3(monkeypatch, capsys, fake_gate):
    def register(sub):
        def func(args):
            raise fake_gate.LicenseError("nope")
        sub.add_parser("repatch").set_defaults(func=func)

    _fake_ext(monkeypatch, "fakeext", register)
    monkeypatch.setattr(cli, "EXTENSION_MODULES", ["fakeext"])
    assert cli.main(["repatch"]) == 3
    assert "nope" in capsys.readouterr().err


def test_unexpected_exception_is_a_clean_exit_1(monkeypatch, capsys):
    def register(sub):
        def func(args):
            raise ZeroDivisionError("oops")
        sub.add_parser("crash").set_defaults(func=func)

    _fake_ext(monkeypatch, "fakeext", register)
    monkeypatch.setattr(cli, "EXTENSION_MODULES", ["fakeext"])
    assert cli.main(["crash"]) == 1
    assert "ZeroDivisionError" in capsys.readouterr().err


# ------------------------------------------------------------------ python -m stereopatch
def test_python_dash_m_entry_point(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), LOCALAPPDATA=str(tmp_path))
    proc = subprocess.run([sys.executable, "-m", "stereopatch", "scan", "--json"], env=env,
                          capture_output=True, text=True)
    assert proc.returncode == 2
    assert json.loads(proc.stdout)["ok"] is False
    fake = mfi.build_fake_install(tmp_path / "lad")
    env["LOCALAPPDATA"] = str(fake.local_app_data)
    proc = subprocess.run([sys.executable, "-m", "stereopatch", "scan", "--json"], env=env,
                          capture_output=True, text=True)
    assert proc.returncode == 0 and json.loads(proc.stdout)["installs"][0]["channel"] == "Stable"


# ------------------------------------------------------------------ interactive consent
class _Tty:
    def isatty(self):
        return True


def _lock_while_running(procs, monkeypatch):
    def locked(path):
        if procs.processes:
            raise PermissionError(13, "in use")

    monkeypatch.setattr(engine, "_check_writable", locked)


@pytest.mark.parametrize("answer, expected_code, killed",
                         [("n", 5, False), ("", 5, False), ("y", 0, True)])
def test_interactive_prompt(env_install, fake_gate, procs, monkeypatch, capsys,
                            answer, expected_code, killed):
    procs.processes = [("Discord.exe", 100)]
    _lock_while_running(procs, monkeypatch)
    monkeypatch.setattr(cli.sys, "stdin", _Tty())
    prompts = []
    monkeypatch.setattr("builtins.input", lambda msg="": prompts.append(msg) or answer)
    code, _, _ = run(capsys, "patch")
    assert code == expected_code and bool(procs.kill_calls) == killed
    assert len(prompts) == 1 and "Close it now" in prompts[0]


def test_prompt_not_shown_when_discord_is_not_running(env_install, fake_gate, procs,
                                                      monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "stdin", _Tty())
    monkeypatch.setattr("builtins.input", lambda msg="": pytest.fail("prompted needlessly"))
    assert run(capsys, "patch")[0] == 0


def test_no_prompt_with_silent_or_json(env_install, fake_gate, procs, monkeypatch, capsys):
    procs.processes = [("Discord.exe", 100)]
    _lock_while_running(procs, monkeypatch)
    monkeypatch.setattr(cli.sys, "stdin", _Tty())
    monkeypatch.setattr("builtins.input", lambda msg="": pytest.fail("prompted"))
    assert run(capsys, "patch", "--silent")[0] == 5
    assert run(capsys, "patch", "--json")[0] == 5
    assert procs.kill_calls == []


def test_restore_of_patched_module_without_backup_is_an_error(env_install, fake_gate, capsys):
    run(capsys, "patch")
    (env_install.module_dir / "discord_voice.node.stereopatch.bak").unlink()
    code, _, err = run(capsys, "restore")
    assert code == 1 and "no_backup" in err
