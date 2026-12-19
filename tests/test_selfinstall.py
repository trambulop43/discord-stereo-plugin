"""Tests for stereopatch.selfinstall.

SAFETY: nothing here may create a real scheduled task, touch the real registry, or look at a real
Discord install. Every seam that could (`_run`, `_winreg`, `_spawn_detached`, `subprocess.run/Popen`)
is replaced by a fake in the autouse ``sandbox`` fixture, and STEREOPATCH_HOME points at a temp dir.
The licensing and app modules do not exist on every branch, so they are faked via sys.modules.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from stereopatch import selfinstall as si


# --------------------------------------------------------------------------- fakes

class FakeWinreg:
    """Just enough of winreg, backed by a dict. Never touches the real registry."""
    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE = 2
    REG_SZ = 1
    REG_DWORD = 4

    def __init__(self) -> None:
        self.keys: dict[str, dict[str, tuple[int, object]]] = {}
        self.fail_create = False

    def CreateKeyEx(self, root, path, reserved, access):  # noqa: N802
        if self.fail_create:
            raise PermissionError("registry is read-only in this test")
        assert root == self.HKEY_CURRENT_USER, "installer must only use HKCU"
        bucket = self.keys.setdefault(path, {})

        class _Key:
            def __enter__(self_inner):
                return bucket

            def __exit__(self_inner, *exc):
                return False

        return _Key()

    def SetValueEx(self, key, name, reserved, kind, value):  # noqa: N802
        key[name] = (kind, value)

    def DeleteKey(self, root, path):  # noqa: N802
        assert root == self.HKEY_CURRENT_USER
        if path not in self.keys:
            raise FileNotFoundError(path)
        del self.keys[path]


class FakeRunner:
    """Replacement for selfinstall._run that records schtasks calls."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.task_exists = False
        self.fail_onlogon = False
        self.fail_xml = False
        self.xml_seen: str | None = None

    def __call__(self, args):
        args = list(args)
        self.calls.append(args)
        assert args[0] == "schtasks", f"unexpected external command: {args}"
        verb = args[1].lower()
        if verb == "/query":
            return subprocess.CompletedProcess(args, 0 if self.task_exists else 1, "", "")
        if verb == "/delete":
            self.task_exists = False
            return subprocess.CompletedProcess(args, 0, "", "")
        if verb == "/create":
            if "/XML" in args:
                if self.fail_xml:
                    return subprocess.CompletedProcess(args, 1, "", "ERROR: Access is denied.")
                self.xml_seen = Path(args[args.index("/XML") + 1]).read_text(encoding="utf-16")
                self.task_exists = True
                return subprocess.CompletedProcess(args, 0, "", "")
            if self.fail_onlogon:
                return subprocess.CompletedProcess(args, 1, "", "ERROR: Access is denied.")
            self.task_exists = True
            return subprocess.CompletedProcess(args, 0, "", "")
        raise AssertionError(f"unexpected schtasks verb: {args}")

    def creates(self) -> list[list[str]]:
        return [c for c in self.calls if c[1].lower() == "/create"]

    def deletes(self) -> list[list[str]]:
        return [c for c in self.calls if c[1].lower() == "/delete"]


class LicenseError(Exception):
    pass


class Fakes(SimpleNamespace):
    pass


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    home = tmp_path / "StereoPatchHome"
    monkeypatch.setenv("STEREOPATCH_HOME", str(home))

    runner = FakeRunner()
    reg = FakeWinreg()
    spawned: list[str] = []
    monkeypatch.setattr(si, "_run", runner)
    monkeypatch.setattr(si, "_winreg", lambda: reg)
    monkeypatch.setattr(si, "_spawn_detached", spawned.append)

    def boom(*a, **k):
        raise AssertionError("real subprocess call attempted during a test")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)

    # fake licensing module
    lic = ModuleType("stereopatch.license")
    lic.saved = []
    lic.licensed = True

    def verify_token(token, machine=None, now=None):
        ok = token == "GOOD"
        return SimpleNamespace(valid=ok, reason="ok" if ok else "bad signature", licensee="t", features=(), expires=0)

    lic.verify_token = verify_token
    lic.save_token = lambda token: lic.saved.append(token)
    lic.current_license = lambda: SimpleNamespace(
        valid=lic.licensed, reason="ok" if lic.licensed else "no license file", licensee=None, features=(), expires=0)
    monkeypatch.setitem(sys.modules, "stereopatch.license", lic)

    # fake app module
    app = ModuleType("stereopatch.app")
    app.installs = [SimpleNamespace(channel="Stable", app_version="1.0.9274")]
    app.patched = []
    app.restored = []
    app.disabled = set()
    app.patch_error = None
    app.patch_statuses = ["applied"]
    app.restore_error = None
    app.list_installs = lambda: list(app.installs)

    def run_patch(install, features, *, close_discord=False, dry_run=False, confirm=None):
        app.patched.append((install, features, close_discord))
        if app.patch_error:
            raise app.patch_error
        return SimpleNamespace(results=[SimpleNamespace(status=s) for s in app.patch_statuses])

    def run_restore(install):
        if app.restore_error:
            raise app.restore_error
        app.restored.append(install)
        return True

    app.run_patch = run_patch
    app.run_restore = run_restore
    app.repatch_allowed = lambda install: install.channel not in app.disabled
    monkeypatch.setitem(sys.modules, "stereopatch.app", app)

    return Fakes(home=home, runner=runner, reg=reg, spawned=spawned, lic=lic, app=app, tmp=tmp_path)


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    """Pretend to be the PyInstaller build: running exe + sibling GUI exe in a 'dist' folder."""
    dist = tmp_path / "dist"
    dist.mkdir()
    cli = dist / si.CLI_EXE
    gui = dist / si.GUI_EXE
    cli.write_bytes(b"MZ-cli")
    gui.write_bytes(b"MZ-gui")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(cli))
    return SimpleNamespace(dist=dist, cli=cli, gui=gui)


def _log_text(home: Path) -> str:
    p = si.log_path(home)
    return p.read_text(encoding="utf-8") if p.exists() else ""


# --------------------------------------------------------------------------- paths

def test_install_dir_env_override_and_default(monkeypatch, tmp_path):
    monkeypatch.setenv("STEREOPATCH_HOME", str(tmp_path / "x"))
    assert si.install_dir() == tmp_path / "x"
    monkeypatch.delenv("STEREOPATCH_HOME")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lad"))
    assert si.install_dir() == tmp_path / "lad" / "StereoPatch"


# --------------------------------------------------------------------------- consent flow

def test_non_silent_declined_changes_nothing(sandbox, frozen, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert si.install(silent=False, key=None) == si.EXIT_FAIL
    out = capsys.readouterr().out
    assert not sandbox.home.exists()
    assert sandbox.runner.calls == []
    assert sandbox.reg.keys == {}
    assert "Cancelled" in out


def test_non_silent_default_answer_is_no(sandbox, frozen, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": "")
    assert si.install(silent=False, key=None) == si.EXIT_FAIL
    assert not sandbox.home.exists()


def test_non_silent_eof_is_no(sandbox, frozen, monkeypatch):
    def eof(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", eof)
    assert si.install(silent=False, key=None) == si.EXIT_FAIL
    assert not sandbox.home.exists()


def test_consent_summary_lists_every_change_and_how_to_turn_off(sandbox, frozen, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert si.install(silent=False, key="GOOD") == si.EXIT_OK
    out = capsys.readouterr().out
    assert str(sandbox.home) in out
    assert si.TASK_NAME in out
    assert "repatch --silent" in out
    assert "HKCU" in out and "Uninstall" in out
    assert "license key" in out.lower()
    # how to turn the patch off, and that restore needs no license
    assert "StereoPatch.exe restore" in out
    assert "uninstall" in out
    assert "no license needed" in out
    assert "switch the patch Off" in out
    assert (sandbox.home / si.CLI_EXE).exists()


def test_yes_flag_skips_prompt_but_prints_summary(sandbox, frozen, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("must not prompt"))
    assert si.install(silent=False, key=None, assume_yes=True) == si.EXIT_OK
    assert si.TASK_NAME in capsys.readouterr().out


def test_silent_prints_nothing_and_never_prompts(sandbox, frozen, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("must not prompt"))
    assert si.install(silent=True, key="GOOD") == si.EXIT_OK
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_windowed_build_uses_message_box(sandbox, frozen, monkeypatch):
    shown = []
    monkeypatch.setattr(sys, "stdin", None)
    monkeypatch.setattr(si, "_messagebox_yes_no", lambda title, text: shown.append((title, text)) or False)
    assert si.install(silent=False, key=None) == si.EXIT_FAIL
    assert shown and "StereoPatchRepatch" in shown[0][1]
    assert not sandbox.home.exists()


# --------------------------------------------------------------------------- key handling

@pytest.mark.parametrize("silent", [True, False])
def test_invalid_key_rejected_and_nothing_installed(sandbox, frozen, monkeypatch, silent, capsys):
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("must not prompt for a bad key"))
    assert si.install(silent=silent, key="BAD") == si.EXIT_LICENSE
    assert not sandbox.home.exists()
    assert sandbox.runner.calls == []
    assert sandbox.reg.keys == {}
    assert sandbox.lic.saved == []
    assert "rejected" in capsys.readouterr().err


def test_key_verifier_exception_is_a_rejection(sandbox, frozen, monkeypatch):
    def explode(token, machine=None, now=None):
        raise ValueError("malformed token")

    monkeypatch.setattr(sandbox.lic, "verify_token", explode)
    assert si.install(silent=True, key="x.y") == si.EXIT_LICENSE
    assert not sandbox.home.exists()


def test_valid_key_is_saved_and_never_logged(sandbox, frozen):
    assert si.install(silent=True, key='  "GOOD"  ') == si.EXIT_OK
    assert sandbox.lic.saved == ["GOOD"]
    assert "GOOD" not in _log_text(sandbox.home)
    assert "GOOD" not in (sandbox.home / si.MANIFEST).read_text()


def test_install_without_key_still_installs(sandbox, frozen):
    assert si.install(silent=True, key=None) == si.EXIT_OK
    assert sandbox.lic.saved == []


# --------------------------------------------------------------------------- what install does

def test_install_copies_both_builds_and_task_runs_gui_build(sandbox, frozen):
    assert si.install(silent=True, key="GOOD") == si.EXIT_OK
    assert (sandbox.home / si.CLI_EXE).read_bytes() == b"MZ-cli"
    assert (sandbox.home / si.GUI_EXE).read_bytes() == b"MZ-gui"
    create = sandbox.runner.creates()[0]
    assert create[:2] == ["schtasks", "/Create"]
    for token in ("/SC", "ONLOGON", "/TN", si.TASK_NAME, "/RL", "LIMITED"):
        assert token in create
    assert "/RU" not in create  # per-user, no explicit principal, no admin
    command = create[create.index("/TR") + 1]
    assert command == f'"{sandbox.home / si.GUI_EXE}" repatch --silent'


def test_registry_entry_is_hkcu_uninstall_with_expected_values(sandbox, frozen):
    si.install(silent=True, key=None)
    entry = sandbox.reg.keys[si.UNINSTALL_KEY]
    assert entry["DisplayName"][1] == "StereoPatch"
    assert entry["InstallLocation"][1] == str(sandbox.home)
    assert entry["UninstallString"][1].endswith(" uninstall")
    assert entry["QuietUninstallString"][1].endswith(" uninstall --silent")
    assert entry["NoModify"] == (sandbox.reg.REG_DWORD, 1)
    assert list(sandbox.reg.keys) == [si.UNINSTALL_KEY]


def test_manifest_and_log_written(sandbox, frozen):
    si.install(silent=True, key=None)
    manifest = (sandbox.home / si.MANIFEST).read_text()
    assert '"task_registered": true' in manifest
    assert "install v" in _log_text(sandbox.home)
    assert si.log_path(sandbox.home).parent == sandbox.home / "logs"


def test_install_is_idempotent(sandbox, frozen):
    assert si.install(silent=True, key="GOOD") == si.EXIT_OK
    snapshot = sorted(p.name for p in sandbox.home.iterdir())
    reg_before = dict(sandbox.reg.keys[si.UNINSTALL_KEY])
    assert si.install(silent=True, key="GOOD") == si.EXIT_OK
    assert sorted(p.name for p in sandbox.home.iterdir()) == snapshot
    assert len(sandbox.reg.keys) == 1
    assert sandbox.reg.keys[si.UNINSTALL_KEY]["InstallLocation"] == reg_before["InstallLocation"]
    for create in sandbox.runner.creates():
        assert "/F" in create  # overwrite the single task instead of failing/duplicating


def test_reinstall_from_installed_copy_does_not_copy_onto_itself(sandbox, frozen, monkeypatch):
    si.install(silent=True, key=None)
    monkeypatch.setattr(sys, "executable", str(sandbox.home / si.CLI_EXE))
    assert si.install(silent=True, key=None) == si.EXIT_OK
    assert (sandbox.home / si.CLI_EXE).read_bytes() == b"MZ-cli"


def test_install_over_locked_exe_renames_it_aside(sandbox, frozen, monkeypatch):
    si.install(silent=True, key=None)
    real_replace = si.os.replace
    state = {"first": True}

    def flaky(src, dst):
        if state["first"] and str(dst).endswith(si.CLI_EXE):
            state["first"] = False
            raise PermissionError("in use")
        return real_replace(src, dst)

    monkeypatch.setattr(si.os, "replace", flaky)
    frozen.cli.write_bytes(b"MZ-cli-v2")
    assert si.install(silent=True, key=None) == si.EXIT_OK
    assert (sandbox.home / si.CLI_EXE).read_bytes() == b"MZ-cli-v2"


def test_no_task_and_pause_repatch_skip_the_task(sandbox, frozen):
    assert si.install(silent=True, key="GOOD", no_task=True) == si.EXIT_OK
    assert sandbox.runner.calls == []
    assert '"task_registered": false' in (sandbox.home / si.MANIFEST).read_text()
    assert si.UNINSTALL_KEY in sandbox.reg.keys


def test_task_falls_back_to_per_user_xml(sandbox, frozen):
    sandbox.runner.fail_onlogon = True
    assert si.install(silent=True, key=None) == si.EXIT_OK
    assert sandbox.runner.xml_seen is not None
    assert "<LogonTrigger>" in sandbox.runner.xml_seen
    assert "LeastPrivilege" in sandbox.runner.xml_seen
    assert "<Hidden>false</Hidden>" in sandbox.runner.xml_seen
    assert "repatch --silent" in sandbox.runner.xml_seen
    assert not (sandbox.home / f"{si.TASK_NAME}.xml").exists()  # temp definition cleaned up


def test_task_failure_is_reported_but_install_stays_usable(sandbox, frozen, capsys):
    sandbox.runner.fail_onlogon = True
    sandbox.runner.fail_xml = True
    assert si.install(silent=True, key="GOOD") == si.EXIT_PARTIAL
    assert (sandbox.home / si.CLI_EXE).exists()
    assert sandbox.lic.saved == ["GOOD"]
    assert "could not be registered" in capsys.readouterr().err
    assert '"task_registered": false' in (sandbox.home / si.MANIFEST).read_text()


def test_registry_failure_is_a_warning_not_a_crash(sandbox, frozen):
    sandbox.reg.fail_create = True
    assert si.install(silent=True, key=None) == si.EXIT_PARTIAL
    assert (sandbox.home / si.CLI_EXE).exists()


def test_failed_first_install_rolls_back(sandbox, frozen, monkeypatch):
    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(si.shutil, "copy2", broken)
    assert si.install(silent=True, key=None) == si.EXIT_FAIL
    assert not sandbox.home.exists()
    assert sandbox.reg.keys == {}


def test_non_frozen_install_writes_a_launcher(sandbox):
    assert not getattr(sys, "frozen", False)
    assert si.install(silent=True, key=None) == si.EXIT_OK
    launcher = (sandbox.home / si.LAUNCHER).read_text()
    assert "-m stereopatch" in launcher and sys.executable in launcher
    create = sandbox.runner.creates()[0]
    assert create[create.index("/TR") + 1] == f'"{sandbox.home / si.LAUNCHER}" repatch --silent'


# --------------------------------------------------------------------------- uninstall

def test_uninstall_cleans_everything(sandbox, frozen):
    si.install(silent=True, key="GOOD")
    assert sandbox.runner.task_exists
    assert si.uninstall(silent=True) == si.EXIT_OK
    assert sandbox.runner.deletes() and sandbox.runner.deletes()[0][:4] == ["schtasks", "/Delete", "/TN", si.TASK_NAME]
    assert not sandbox.runner.task_exists
    assert sandbox.reg.keys == {}
    assert sandbox.app.restored == sandbox.app.installs
    assert not sandbox.home.exists()
    assert sandbox.spawned == []  # nothing locked, no delayed helper needed


def test_uninstall_keep_patch_does_not_restore(sandbox, frozen):
    si.install(silent=True, key=None)
    assert si.uninstall(silent=True, restore=False) == si.EXIT_OK
    assert sandbox.app.restored == []
    assert not sandbox.home.exists()


def test_uninstall_when_nothing_installed_is_ok(sandbox):
    assert si.uninstall(silent=True) == si.EXIT_OK
    assert sandbox.runner.deletes() == []  # task query said "absent"


def test_uninstall_declined_changes_nothing(sandbox, frozen, monkeypatch):
    si.install(silent=True, key=None)
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert si.uninstall(silent=False) == si.EXIT_FAIL
    assert sandbox.runner.task_exists and sandbox.reg.keys and sandbox.home.exists()


def test_uninstall_consent_mentions_restore_needs_no_license(sandbox, frozen, monkeypatch, capsys):
    si.install(silent=True, key=None)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert si.uninstall(silent=False) == si.EXIT_OK
    out = capsys.readouterr().out
    assert "ORIGINAL" in out and si.TASK_NAME in out and "license.key" in out


def test_uninstall_restore_failure_keeps_program_but_removes_task(sandbox, frozen, capsys):
    si.install(silent=True, key=None)
    sandbox.app.restore_error = PermissionError("file in use")
    assert si.uninstall(silent=True) == si.EXIT_FAIL
    assert not sandbox.runner.task_exists          # no more re-patching
    assert (sandbox.home / si.CLI_EXE).exists()     # so the user can retry
    assert si.UNINSTALL_KEY in sandbox.reg.keys
    assert "Restore failed" in capsys.readouterr().err
    # retry succeeds once the problem is gone
    sandbox.app.restore_error = None
    assert si.uninstall(silent=True) == si.EXIT_OK
    assert not sandbox.home.exists()


def test_uninstall_running_exe_is_deleted_by_delayed_helper(sandbox, frozen, monkeypatch):
    si.install(silent=True, key=None)
    real_delete = si._delete_file

    def locked(path):
        if path.name == si.CLI_EXE:
            raise PermissionError("running")
        real_delete(path)

    monkeypatch.setattr(si, "_delete_file", locked)
    assert si.uninstall(silent=True) == si.EXIT_OK
    assert len(sandbox.spawned) == 1
    cmdline = sandbox.spawned[0]
    assert cmdline.startswith("cmd.exe")
    assert str(sandbox.home / si.CLI_EXE) in cmdline and f'rmdir "{sandbox.home}"' in cmdline
    assert si.GUI_EXE not in cmdline  # only the locked file is queued


def test_uninstall_never_deletes_foreign_files(sandbox, frozen):
    sandbox.home.mkdir()
    keep = sandbox.home / "mine.txt"
    keep.write_text("precious")
    si.install(silent=True, key=None)
    assert si.uninstall(silent=True) == si.EXIT_OK
    assert keep.read_text() == "precious"
    assert not (sandbox.home / si.CLI_EXE).exists()
    assert not (sandbox.home / "logs").exists()


# --------------------------------------------------------------------------- repatch

def test_repatch_without_license_is_quiet_exit_3(sandbox, frozen, capsys):
    si.install(silent=True, key=None)
    sandbox.lic.licensed = False
    assert si.repatch(silent=True) == si.EXIT_LICENSE
    assert sandbox.app.patched == []
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
    assert "repatch skipped: not licensed" in _log_text(sandbox.home)


def test_repatch_with_license_patches_every_install(sandbox, frozen, capsys):
    si.install(silent=True, key="GOOD")
    sandbox.app.installs = [SimpleNamespace(channel="Stable", app_version="1.0.9274"),
                            SimpleNamespace(channel="PTB", app_version="1.0.1")]
    assert si.repatch(silent=True) == si.EXIT_OK
    assert [(i.channel, feats, close) for i, feats, close in sandbox.app.patched] == [
        ("Stable", None, False), ("PTB", None, False)]  # never closes Discord
    assert capsys.readouterr().out == ""
    log = _log_text(sandbox.home)
    assert "Stable 1.0.9274: patched" in log and "PTB 1.0.1: patched" in log


def test_repatch_non_silent_also_prints(sandbox, frozen, capsys):
    si.install(silent=True, key=None)
    assert si.repatch(silent=False) == si.EXIT_OK
    assert "patched" in capsys.readouterr().out


def test_repatch_skips_user_disabled_installs(sandbox, frozen):
    si.install(silent=True, key="GOOD")
    sandbox.app.installs = [SimpleNamespace(channel="Stable", app_version="1"),
                            SimpleNamespace(channel="PTB", app_version="2")]
    sandbox.app.disabled = {"Stable"}
    assert si.repatch(silent=True) == si.EXIT_OK
    assert [i.channel for i, *_ in sandbox.app.patched] == ["PTB"]
    assert "Stable 1: skipped: user disabled" in _log_text(sandbox.home)


def test_repatch_all_disabled_is_success_and_patches_nothing(sandbox, frozen):
    si.install(silent=True, key="GOOD")
    sandbox.app.disabled = {"Stable"}
    assert si.repatch(silent=True) == si.EXIT_OK
    assert sandbox.app.patched == []


def test_repatch_unreadable_setting_fails_safe(sandbox, frozen, monkeypatch):
    si.install(silent=True, key="GOOD")

    def broken(install):
        raise OSError("state file unreadable")

    monkeypatch.setattr(sandbox.app, "repatch_allowed", broken)
    assert si.repatch(silent=True) == si.EXIT_OK
    assert sandbox.app.patched == []
    assert "could not read the on/off setting" in _log_text(sandbox.home)


def test_repatch_works_when_core_has_no_repatch_allowed(sandbox, frozen, monkeypatch):
    si.install(silent=True, key="GOOD")
    monkeypatch.delattr(sandbox.app, "repatch_allowed")
    assert si.repatch(silent=True) == si.EXIT_OK
    assert len(sandbox.app.patched) == 1


def test_repatch_no_installs(sandbox, frozen):
    si.install(silent=True, key="GOOD")
    sandbox.app.installs = []
    assert si.repatch(silent=True) == si.EXIT_NO_INSTALLS


def test_repatch_signature_problem(sandbox, frozen):
    si.install(silent=True, key="GOOD")
    sandbox.app.patch_statuses = ["applied", "no_match"]
    assert si.repatch(silent=True) == si.EXIT_SIGNATURE


def test_repatch_already_patched_is_ok(sandbox, frozen):
    si.install(silent=True, key="GOOD")
    sandbox.app.patch_statuses = ["already"]
    assert si.repatch(silent=True) == si.EXIT_OK
    assert "already patched" in _log_text(sandbox.home)


def test_repatch_discord_running_and_license_errors_map_to_codes(sandbox, frozen):
    class DiscordRunningError(Exception):
        pass

    si.install(silent=True, key="GOOD")
    sandbox.app.patch_error = DiscordRunningError("locked")
    assert si.repatch(silent=True) == si.EXIT_RUNNING
    sandbox.app.patch_error = LicenseError("expired")
    assert si.repatch(silent=True) == si.EXIT_LICENSE
    sandbox.app.patch_error = RuntimeError("boom")
    assert si.repatch(silent=True) == si.EXIT_FAIL


def test_repatch_without_install_dir_does_not_create_one(sandbox):
    assert si.repatch(silent=True) == si.EXIT_OK
    assert not sandbox.home.exists()  # logging never creates the install dir


# --------------------------------------------------------------------------- CLI wiring

def _parser():
    parser = argparse.ArgumentParser(prog="stereopatch")
    sub = parser.add_subparsers(dest="command")
    si.register(sub)
    return parser


def test_register_adds_three_subcommands_with_the_documented_flags():
    parser = _parser()
    a = parser.parse_args(["install", "--silent", "--key", "TOK", "--no-task"])
    assert (a.silent, a.key, a.no_task) == (True, "TOK", True)
    assert parser.parse_args(["install", "--pause-repatch"]).no_task is True
    u = parser.parse_args(["uninstall", "--silent", "--keep-patch"])
    assert (u.silent, u.keep_patch) == (True, True)
    assert parser.parse_args(["repatch", "--silent"]).silent is True
    for name in ("install", "uninstall", "repatch"):
        assert callable(parser.parse_args([name]).func)


def test_subcommand_flags_do_not_clobber_root_flags():
    parser = argparse.ArgumentParser(prog="stereopatch")
    parser.add_argument("--silent", action="store_true")
    sub = parser.add_subparsers(dest="command")
    si.register(sub)
    args = parser.parse_args(["--silent", "install"])
    assert args.silent is True


def test_cli_install_roundtrip_through_func(sandbox, frozen):
    args = _parser().parse_args(["install", "--silent", "--key", "GOOD"])
    assert args.func(args) == si.EXIT_OK
    args = _parser().parse_args(["repatch", "--silent"])
    assert args.func(args) == si.EXIT_OK
    args = _parser().parse_args(["uninstall", "--silent", "--keep-patch"])
    assert args.func(args) == si.EXIT_OK
    assert not sandbox.home.exists()


def test_main_without_command_prints_help(capsys):
    assert si.main([]) == 0
    assert "install" in capsys.readouterr().out


def test_sandbox_blocks_real_subprocesses():
    with pytest.raises(AssertionError):
        subprocess.run(["schtasks", "/Query"])


# --------------------------------------------------------------------------- packaging files / docs stay in sync

PACKAGING = Path(__file__).resolve().parents[1] / "packaging"


def test_packaging_dir_must_not_shadow_the_packaging_library():
    assert not (PACKAGING / "__init__.py").exists()


def test_deploy_example_shows_the_mass_install_command():
    text = (PACKAGING / "deploy-example.ps1").read_text(encoding="utf-8")
    assert "StereoPatch.exe install --silent --key <TOKEN>" in text
    assert "uninstall" in text


def test_readme_documents_every_change_and_how_to_turn_off():
    text = (PACKAGING / "README.md").read_text(encoding="utf-8")
    for needle in (si.TASK_NAME, si.UNINSTALL_KEY, "%LocalAppData%\\StereoPatch", "license.key", "install.json",
                   "restore", "--pause-repatch", "--no-task", "skipped: user disabled", "no license"):
        assert needle in text, needle
    for value in _uninstall_value_names():
        assert value in text, value


def _uninstall_value_names():
    import tempfile

    return si._uninstall_values(Path(tempfile.gettempdir()) / "nonexistent-sp-home").keys()


def test_spec_bundles_signatures_pillow_and_both_builds():
    spec = (PACKAGING / "stereopatch.spec").read_text(encoding="utf-8")
    for needle in ("PIL.ImageTk", "signatures", "console=True", "console=False",
                   "stereopatch.cli_license", "stereopatch.cli_trace", "stereopatch.jspatches",
                   "stereopatch.gui.cli_hook", "stereopatch.gate", "stereopatch.app",
                   si.CLI_EXE.removesuffix(".exe"), si.GUI_EXE.removesuffix(".exe")):
        assert needle in spec, needle
