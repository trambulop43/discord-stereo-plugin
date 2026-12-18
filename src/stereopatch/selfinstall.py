"""Self-install, uninstall and re-patch for the mass-deployable package.

Everything this module changes on a machine is listed in ``packaging/README.md`` and shown to
the user (non-silent mode) before anything is touched. Nothing else is persisted:

* the install directory (``%LocalAppData%\\StereoPatch``, override: env ``STEREOPATCH_HOME``)
* the license key file written by ``license.save_token`` (only if ``--key`` is given)
* one per-user scheduled task ``StereoPatchRepatch`` (logon trigger, no admin needed)
* one per-user uninstall entry under ``HKCU\\...\\Uninstall\\StereoPatch``

Other modules (``license``, ``app``) are imported lazily so this file works on its own and can
be tested with fakes.

Exit codes follow docs/CONTRACTS.md (0 ok, 2 no installs, 3 license, 4 signature problem,
5 Discord running) plus ``1`` (failed / cancelled) and ``6`` (installed, but the re-patch task or
uninstall entry could not be created; pass ``--no-task`` to opt out of the task on purpose).
"""
from __future__ import annotations

import argparse
import getpass
import importlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Iterable, Sequence
from xml.sax.saxutils import escape as _xml_escape

from . import __version__

APP_NAME = "StereoPatch"
TASK_NAME = "StereoPatchRepatch"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\StereoPatch"
CLI_EXE = "StereoPatch.exe"        # console build: CLI, scripted/silent deployment
GUI_EXE = "StereoPatchGUI.exe"     # windowed build: GUI, and what the logon task runs (no console flash)
LAUNCHER = "StereoPatch.cmd"       # only for non-frozen (development) installs
MANIFEST = "install.json"
LOG_NAME = "stereopatch.log"
LOG_MAX_BYTES = 1_000_000

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_NO_INSTALLS = 2
EXIT_LICENSE = 3
EXIT_SIGNATURE = 4
EXIT_RUNNING = 5
EXIT_PARTIAL = 6

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

TURN_OFF_HELP = (
    "Turning the patch off again (any time, no license needed):\n"
    "  * GUI: switch the patch Off (restores the original voice module and keeps it off).\n"
    "  * CLI: StereoPatch.exe restore\n"
    "  * Remove everything: StereoPatch.exe uninstall   (or Apps & features > StereoPatch)"
)


# --------------------------------------------------------------------------- paths / output

def install_dir() -> Path:
    """Install target: ``%LocalAppData%\\StereoPatch`` (env ``STEREOPATCH_HOME`` overrides)."""
    override = os.environ.get("STEREOPATCH_HOME")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / APP_NAME


def log_path(home: Path | None = None) -> Path:
    return (home or install_dir()) / "logs" / LOG_NAME


def _log(msg: str, *, home: Path | None = None) -> None:
    """Append a timestamped line to the install log. Never creates the install dir itself.

    Failures to log are swallowed (logging must never break an install or the logon task).
    """
    home = home or install_dir()
    if not home.exists():
        return
    path = log_path(home)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > LOG_MAX_BYTES:
            os.replace(path, path.with_suffix(".log.1"))
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except OSError:
        pass


def _say(msg: str = "") -> None:
    if sys.stdout is not None:
        try:
            print(msg)
        except (OSError, ValueError):
            pass


def _err(msg: str) -> None:
    if sys.stderr is not None:
        try:
            print(msg, file=sys.stderr)
        except (OSError, ValueError):
            pass


def _lazy(name: str) -> ModuleType:
    """Import a sibling module on demand (works with fakes placed in sys.modules)."""
    return importlib.import_module(name)


# --------------------------------------------------------------------------- consent

def _messagebox_yes_no(title: str, text: str) -> bool:  # pragma: no cover - needs a desktop
    import ctypes

    mb_yesno, mb_iconquestion, mb_topmost = 0x4, 0x20, 0x40000
    return ctypes.windll.user32.MessageBoxW(0, text, title, mb_yesno | mb_iconquestion | mb_topmost) == 6


def _ask_yes_no(title: str, text: str) -> bool:
    """y/N on the console; a message box when there is no console (windowed build)."""
    if sys.stdin is None or sys.stdout is None:
        return _messagebox_yes_no(title, text)
    try:
        answer = input("Proceed? [y/N] ")
    except (EOFError, OSError):
        return False
    return answer.strip().lower() in ("y", "yes")


# --------------------------------------------------------------------------- subprocess / registry seams

def _run(args: Sequence[str]) -> "subprocess.CompletedProcess[str]":
    """Run a helper (schtasks). Single seam so tests never spawn anything."""
    try:
        return subprocess.run(
            list(args), capture_output=True, text=True, errors="replace",
            timeout=60, creationflags=_NO_WINDOW, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(list(args), 127, "", str(exc))


def _spawn_detached(cmdline: str) -> None:
    """Start a detached helper that outlives this process (used for self-delete)."""
    subprocess.Popen(  # noqa: S603 - fixed, locally built command line
        cmdline, creationflags=_DETACHED | _NO_WINDOW, close_fds=True,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _winreg() -> Any:
    import winreg

    return winreg


def _reg_write_uninstall(values: dict[str, Any]) -> None:
    wr = _winreg()
    with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, UNINSTALL_KEY, 0, wr.KEY_SET_VALUE) as key:
        for name, value in values.items():
            kind = wr.REG_DWORD if isinstance(value, int) else wr.REG_SZ
            wr.SetValueEx(key, name, 0, kind, value)


def _reg_delete_uninstall() -> bool:
    """Delete our uninstall entry. True if it existed."""
    wr = _winreg()
    try:
        wr.DeleteKey(wr.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except FileNotFoundError:
        return False
    return True


# --------------------------------------------------------------------------- scheduled task

def _task_xml(exe: Path) -> str:
    """Per-user logon task definition (fallback when ``/SC ONLOGON`` is refused without admin)."""
    domain = os.environ.get("USERDOMAIN") or os.environ.get("COMPUTERNAME") or ""
    user = getpass.getuser()
    who = _xml_escape(f"{domain}\\{user}" if domain else user)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>{APP_NAME}</Author>
    <Description>Re-applies the StereoPatch voice patch after Discord updates (only with a valid license, and only if you have not turned the patch off).</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{who}</UserId>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{who}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <Hidden>false</Hidden>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{_xml_escape(str(exe))}</Command>
      <Arguments>repatch --silent</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def _task_exists() -> bool:
    return _run(["schtasks", "/Query", "/TN", TASK_NAME]).returncode == 0


def _register_task(exe: Path, home: Path) -> bool:
    """Create the per-user logon task. Returns True on success.

    1. ``schtasks /Create /SC ONLOGON ... /RL LIMITED`` (the documented command).
    2. If that is refused (some systems need admin for the generic logon trigger), retry with an
       XML definition whose trigger is limited to the current user, which needs no elevation.
    """
    command = f'"{exe}" repatch --silent'
    proc = _run(["schtasks", "/Create", "/SC", "ONLOGON", "/TN", TASK_NAME,
                 "/TR", command, "/RL", "LIMITED", "/F"])
    if proc.returncode == 0:
        _log(f"scheduled task {TASK_NAME} registered (ONLOGON): {command}", home=home)
        return True
    _log(f"schtasks /SC ONLOGON failed rc={proc.returncode}: {(proc.stderr or proc.stdout or '').strip()}; "
         "retrying with per-user XML", home=home)
    xml_path = home / f"{TASK_NAME}.xml"
    try:
        xml_path.write_text(_task_xml(exe), encoding="utf-16")
        proc = _run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(xml_path), "/F"])
    finally:
        try:
            xml_path.unlink()
        except OSError:
            pass
    if proc.returncode == 0:
        _log(f"scheduled task {TASK_NAME} registered (per-user XML): {command}", home=home)
        return True
    _log(f"scheduled task registration failed rc={proc.returncode}: {(proc.stderr or proc.stdout or '').strip()}",
         home=home)
    return False


def _delete_task(home: Path | None = None) -> bool:
    """Remove the task if present. True if it was there and is now gone."""
    if not _task_exists():
        return False
    proc = _run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"])
    _log(f"scheduled task {TASK_NAME} delete rc={proc.returncode}", home=home)
    return proc.returncode == 0


# --------------------------------------------------------------------------- files

def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve() or os.path.samefile(a, b)
    except OSError:
        return False


def _copy_atomic(src: Path, dst: Path) -> None:
    """Copy via a temp file; a running (locked) exe is renamed aside instead of overwritten."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    try:
        shutil.copy2(src, tmp)
        try:
            os.replace(tmp, dst)
        except PermissionError:
            os.replace(dst, dst.with_name(f"{dst.name}.{int(time.time())}.old"))
            os.replace(tmp, dst)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _write_launcher(dst: Path) -> None:
    """Development (non-frozen) install: a tiny .cmd that runs the module with this interpreter."""
    pkg_parent = Path(__file__).resolve().parents[1]
    dst.write_text(
        "@echo off\r\n"
        "rem StereoPatch launcher (development install, not a frozen build)\r\n"
        f'set "PYTHONPATH={pkg_parent};%PYTHONPATH%"\r\n'
        f'"{sys.executable}" -m stereopatch %*\r\n'
        "exit /b %ERRORLEVEL%\r\n",
        encoding="ascii", errors="replace",
    )


def _place_files(home: Path) -> list[Path]:
    """Copy the running program into ``home``. Returns the files now present there."""
    home.mkdir(parents=True, exist_ok=True)
    placed: list[Path] = []
    if _is_frozen():
        running = Path(sys.executable)
        own_name = GUI_EXE if running.name.lower() == GUI_EXE.lower() else CLI_EXE
        sources: dict[str, Path] = {own_name: running}
        for sibling in (CLI_EXE, GUI_EXE):  # ship the sibling build too when it sits next to us
            candidate = running.with_name(sibling)
            if sibling not in sources and candidate.is_file():
                sources[sibling] = candidate
        for name, src in sources.items():
            dst = home / name
            if not _same_file(src, dst):
                _copy_atomic(src, dst)
            placed.append(dst)
    else:
        dst = home / LAUNCHER
        _write_launcher(dst)
        placed.append(dst)
    for stale in home.glob("*.old"):
        try:
            stale.unlink()
        except OSError:
            pass
    return placed


def _task_exe(home: Path) -> Path:
    """The program the logon task runs: the windowed build if present (no console flash)."""
    for name in (GUI_EXE, CLI_EXE, LAUNCHER):
        if (home / name).is_file():
            return home / name
    return home / CLI_EXE


def _known_files(home: Path) -> list[Path]:
    return [home / n for n in (CLI_EXE, GUI_EXE, LAUNCHER, MANIFEST, f"{TASK_NAME}.xml")] + sorted(home.glob("*.old")) \
        + sorted(home.glob("*.tmp"))


def _delete_file(path: Path) -> None:
    path.unlink()


def _remove_install_dir(home: Path) -> tuple[bool, list[Path]]:
    """Remove only what we put there. Returns (dir_gone, files_that_are_still_locked).

    Unknown files are never touched: if the user (or STEREOPATCH_HOME) points at a folder holding
    other things, those stay and so does the folder.
    """
    locked: list[Path] = []
    if not home.exists():
        return True, locked
    shutil.rmtree(home / "logs", ignore_errors=True)
    for path in _known_files(home):
        if path.exists():
            try:
                _delete_file(path)
            except OSError:
                locked.append(path)  # typically our own running exe
    try:
        home.rmdir()
        return True, locked
    except OSError:
        return False, locked


def _schedule_delayed_cleanup(home: Path, files: Iterable[Path]) -> str:
    """Detached helper that deletes our (then unlocked) exe and the folder after we exit."""
    dels = " ".join(f'"{f}"' for f in files)
    line = (f'ping -n 4 127.0.0.1 >nul & del /f /q {dels} & '
            f'ping -n 6 127.0.0.1 >nul & del /f /q {dels} & rmdir "{home}"')
    cmdline = f'cmd.exe /d /s /c "{line}"'
    _spawn_detached(cmdline)
    return cmdline


# --------------------------------------------------------------------------- install

def _clean_key(key: str | None) -> str | None:
    if key is None:
        return None
    key = key.strip().strip('"').strip("'").strip()
    return key or None


def _install_plan(home: Path, key_given: bool, no_task: bool) -> str:
    exe_desc = f"{CLI_EXE} / {GUI_EXE}" if _is_frozen() else f"{LAUNCHER} (development launcher)"
    lines = [
        f"{APP_NAME} {__version__}: this will make exactly the following changes for the CURRENT USER only",
        "(no administrator rights, nothing machine-wide, Discord itself is NOT modified by installing):",
        "",
        f"  1. Folder     {home}",
        f"                 holds: {exe_desc}, install.json, logs\\{LOG_NAME}",
    ]
    n = 2
    if key_given:
        lines += [f"  {n}. License    your license key is saved with the licensing module "
                  "(%APPDATA%\\StereoPatch\\license.key)"]
        n += 1
    if no_task:
        lines += [f"  {n}. Task       NOT registered (--no-task / --pause-repatch): the patch is never re-applied "
                  "automatically; run 'repatch' yourself after Discord updates"]
    else:
        lines += [f"  {n}. Task       scheduled task '{TASK_NAME}' (per user, at logon, limited rights) running:",
                  f'                 "{home / (GUI_EXE if _is_frozen() else LAUNCHER)}" repatch --silent',
                  "                 It re-applies the patch after Discord updates, only with a valid license,",
                  "                 and skips any install where you have turned the patch off."]
    n += 1
    lines += [f"  {n}. Registry   HKCU\\{UNINSTALL_KEY}",
              "                 (the 'Apps & features' uninstall entry; current user only)",
              ""]
    if not key_given:
        lines += ["No license key was supplied: patching stays inactive until a valid key is added.", ""]
    lines += [TURN_OFF_HELP, "", f"Log file: {log_path(home)}"]
    return "\n".join(lines)


def _validate_key(key: str) -> tuple[int, str] | None:
    """None when the key is acceptable, else (exit_code, message). Nothing is written."""
    try:
        lic = _lazy("stereopatch.license")
    except ImportError:
        return EXIT_FAIL, "license module is not available in this build; refusing to install a key."
    try:
        result = lic.verify_token(key)
    except Exception as exc:  # malformed token etc. must not crash the installer
        return EXIT_LICENSE, f"license key rejected: {exc}"
    if not getattr(result, "valid", False):
        return EXIT_LICENSE, f"license key rejected: {getattr(result, 'reason', 'invalid')}"
    return None


def _uninstall_values(home: Path) -> dict[str, Any]:
    ui_exe = _task_exe(home)
    size_kb = 0
    for path in _known_files(home):
        try:
            size_kb += path.stat().st_size // 1024
        except OSError:
            pass
    return {
        "DisplayName": APP_NAME,
        "DisplayVersion": __version__,
        "Publisher": APP_NAME,
        "InstallLocation": str(home),
        "InstallDate": time.strftime("%Y%m%d"),
        "DisplayIcon": str(ui_exe),
        "UninstallString": f'"{ui_exe}" uninstall',
        "QuietUninstallString": f'"{ui_exe}" uninstall --silent',
        "EstimatedSize": int(size_kb),
        "NoModify": 1,
        "NoRepair": 1,
    }


def install(silent: bool, key: str | None, no_task: bool = False, *, assume_yes: bool = False) -> int:
    """Install for the current user. Returns an exit code (see module docstring)."""
    home = install_dir()
    key = _clean_key(key)

    if key:
        problem = _validate_key(key)
        if problem is not None:
            code, message = problem
            _err(message + " Nothing was installed.")
            return code

    plan = _install_plan(home, key_given=bool(key), no_task=no_task)
    if not silent:
        _say(plan)
        _say()
        if not assume_yes and not _ask_yes_no(f"Install {APP_NAME}?", plan):
            _say("Cancelled. Nothing was changed.")
            return EXIT_FAIL

    existed = home.exists()
    warnings: list[str] = []
    task_ok = False
    reg_ok = False
    try:
        placed = _place_files(home)
        _log(f"install v{__version__} to {home}; files: {', '.join(p.name for p in placed)}", home=home)

        if key:
            _lazy("stereopatch.license").save_token(key)
            _log("license key saved (value not logged)", home=home)

        if no_task:
            _log("scheduled task skipped (--no-task)", home=home)
        else:
            task_ok = _register_task(_task_exe(home), home)
            if not task_ok:
                warnings.append(f"scheduled task '{TASK_NAME}' could not be registered; "
                                "run 'repatch' manually after Discord updates")
        try:
            _reg_write_uninstall(_uninstall_values(home))
            reg_ok = True
            _log("uninstall entry written", home=home)
        except OSError as exc:
            _log(f"uninstall entry failed: {exc}", home=home)
            warnings.append("could not write the Apps & features uninstall entry")

        manifest = {
            "app": APP_NAME, "version": __version__, "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "files": [p.name for p in placed], "task_registered": task_ok, "uninstall_entry": reg_ok,
            "key_saved": bool(key), "warnings": warnings,
        }
        (home / MANIFEST).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    except Exception as exc:
        _log(f"install failed: {exc!r}", home=home)
        _err(f"Install failed: {exc}")
        if not existed:  # leave nothing half-done behind a first-time install
            _delete_task(home)
            try:
                _reg_delete_uninstall()
            except OSError:
                pass
            _remove_install_dir(home)
        return EXIT_FAIL

    if warnings:
        for w in warnings:
            _err(f"WARNING: {w}")
    if not silent:
        _say(f"Installed to {home}.")
        _say("The first automatic re-patch happens at your next logon "
             f"(or run: {_task_exe(home).name} repatch).")
    return EXIT_PARTIAL if warnings else EXIT_OK


# --------------------------------------------------------------------------- uninstall

def _uninstall_plan(home: Path, restore: bool) -> str:
    lines = [
        f"{APP_NAME}: this will remove exactly what the installer added (current user only):",
        "",
        f"  1. Scheduled task '{TASK_NAME}' (if present)",
        "  2. " + ("Restore the ORIGINAL Discord voice module from the backup (all detected installs)"
                    if restore else "Leave the Discord voice module as it is (--keep-patch)"),
        f"  3. Registry entry HKCU\\{UNINSTALL_KEY}",
        f"  4. Files in {home} (program, install.json, logs); files of yours in that folder are left alone",
        "",
        "The license key file (%APPDATA%\\StereoPatch\\license.key) is left in place so a reinstall needs no new key;",
        "delete it yourself if you want it gone.",
    ]
    return "\n".join(lines)


def _restore_all() -> tuple[int, list[str]]:
    """Restore every detected install. Returns (restored_count, error_messages)."""
    errors: list[str] = []
    try:
        app = _lazy("stereopatch.app")
    except ImportError as exc:
        return 0, [f"restore engine unavailable ({exc})"]
    restored = 0
    try:
        installs = list(app.list_installs())
    except Exception as exc:
        return 0, [f"could not list Discord installs: {exc}"]
    for inst in installs:
        label = f"{getattr(inst, 'channel', '?')} {getattr(inst, 'app_version', '')}".strip()
        try:
            if app.run_restore(inst):
                restored += 1
                _log(f"restored original voice module: {label}")
            else:
                _log(f"nothing to restore: {label}")
        except Exception as exc:
            errors.append(f"{label}: {exc}")
            _log(f"restore failed for {label}: {exc!r}")
    return restored, errors


def _purge_all() -> None:
    """After a successful restore, delete our ~22 MB backup + manifest + state per install.
    Best effort: a failure here never blocks the uninstall."""
    try:
        app = _lazy("stereopatch.app")
        installs = list(app.list_installs())
    except Exception as exc:
        _log(f"backup cleanup skipped: {exc}")
        return
    purge = getattr(app, "run_purge", None)
    if purge is None:
        return
    for inst in installs:
        label = f"{getattr(inst, 'channel', '?')} {getattr(inst, 'app_version', '')}".strip()
        try:
            removed = purge(inst)
            _log(f"removed {len(removed)} backup file(s): {label}")
        except Exception as exc:
            _log(f"backup cleanup skipped for {label}: {exc}")


def uninstall(silent: bool, restore: bool = True, *, assume_yes: bool = False) -> int:
    """Reverse :func:`install`. Task first (so nothing re-patches), then restore, then the rest."""
    home = install_dir()
    plan = _uninstall_plan(home, restore)
    if not silent:
        _say(plan)
        _say()
        if not assume_yes and not _ask_yes_no(f"Uninstall {APP_NAME}?", plan):
            _say("Cancelled. Nothing was changed.")
            return EXIT_FAIL

    _log("uninstall started", home=home)
    removed_task = _delete_task(home)

    if restore:
        restored, errors = _restore_all()
        if errors:
            for e in errors:
                _err(f"Restore failed: {e}")
            _err("The re-patch task is removed, but the original voice module was NOT fully restored. "
                 f"{APP_NAME} stays installed so you can retry: close Discord and run uninstall again "
                 "(or 'restore'). Use --keep-patch to uninstall without restoring.")
            _log("uninstall aborted after restore errors; program kept", home=home)
            return EXIT_FAIL
        if not silent:
            _say(f"Restored {restored} Discord install(s).")
        _purge_all()

    try:
        reg_removed = _reg_delete_uninstall()
    except OSError as exc:
        reg_removed = False
        _log(f"uninstall entry removal failed: {exc}", home=home)
    _log(f"task removed={removed_task} registry removed={reg_removed}", home=home)

    _log("removing program files and logs", home=home)  # last log line: the logs folder goes next
    gone, locked = _remove_install_dir(home)
    if not gone and locked:
        _schedule_delayed_cleanup(home, locked)  # our own running exe: deleted after we exit
    elif not gone and not silent:
        _say(f"Left {home} in place: it contains files that are not ours.")
    if not silent:
        _say("Uninstalled.")
    return EXIT_OK


# --------------------------------------------------------------------------- repatch (scheduled task)

def _exit_for_exception(exc: BaseException) -> int:
    name = type(exc).__name__.lower()
    if "license" in name:
        return EXIT_LICENSE
    if "running" in name:
        return EXIT_RUNNING
    return EXIT_FAIL


def repatch(silent: bool = True) -> int:
    """Patch every detected install if licensed and not turned off by the user.

    Quiet by design (it runs at logon). Everything goes to the log; with ``silent=False`` the
    same lines are printed too. Never closes Discord.
    """
    home = install_dir()

    def note(msg: str) -> None:
        _log(msg, home=home)
        if not silent:
            _say(msg)

    try:
        lic = _lazy("stereopatch.license")
        status = lic.current_license()
    except Exception as exc:
        note(f"repatch skipped: license check unavailable ({exc})")
        return EXIT_LICENSE
    if not getattr(status, "valid", False):
        note(f"repatch skipped: not licensed ({getattr(status, 'reason', 'no valid license')})")
        return EXIT_LICENSE

    try:
        app = _lazy("stereopatch.app")
        installs = list(app.list_installs())
    except Exception as exc:
        note(f"repatch failed: cannot list Discord installs ({exc})")
        return EXIT_FAIL
    if not installs:
        note("repatch: no Discord installs found")
        return EXIT_NO_INSTALLS

    allowed: Callable[[Any], bool] | None = getattr(app, "repatch_allowed", None)
    codes: list[int] = [EXIT_OK]
    for inst in installs:
        label = f"{getattr(inst, 'channel', '?')} {getattr(inst, 'app_version', '')}".strip()
        if allowed is not None:
            try:
                ok = bool(allowed(inst))
            except Exception as exc:  # unknown preference: do not touch the user's Discord
                note(f"{label}: skipped: could not read the on/off setting ({exc})")
                continue
            if not ok:
                note(f"{label}: skipped: user disabled")
                continue
        try:
            report = app.run_patch(inst, None, close_discord=False)
        except Exception as exc:
            code = _exit_for_exception(exc)
            note(f"{label}: patch failed ({type(exc).__name__}: {exc})")
            codes.append(code)
            continue
        statuses = [getattr(r, "status", "") for r in getattr(report, "results", [])]
        if any(s in ("no_match", "ambiguous") for s in statuses):
            note(f"{label}: signature problem ({', '.join(sorted(set(statuses)))})")
            codes.append(EXIT_SIGNATURE)
        elif "applied" in statuses:
            note(f"{label}: patched ({statuses.count('applied')} signature(s) applied)")
        else:
            note(f"{label}: already patched / nothing to do")
    return max(codes)


# --------------------------------------------------------------------------- CLI wiring

_SUPPRESS = argparse.SUPPRESS  # do not clobber same-named flags defined on the root parser


def _cmd_install(args: argparse.Namespace) -> int:
    return install(
        silent=bool(getattr(args, "silent", False)),
        key=getattr(args, "key", None),
        no_task=bool(getattr(args, "no_task", False)),
        assume_yes=bool(getattr(args, "yes", False)),
    )


def _cmd_uninstall(args: argparse.Namespace) -> int:
    return uninstall(
        silent=bool(getattr(args, "silent", False)),
        restore=not bool(getattr(args, "keep_patch", False)),
        assume_yes=bool(getattr(args, "yes", False)),
    )


def _cmd_repatch(args: argparse.Namespace) -> int:
    return repatch(silent=bool(getattr(args, "silent", False)))


def register(sub: Any) -> None:
    """Add ``install``, ``uninstall`` and ``repatch`` to the CLI's subparsers."""
    p = sub.add_parser(
        "install", help="install for this user (copies the program, registers the re-patch task)",
        description=f"Install {APP_NAME} for the current user. Shows exactly what changes and asks "
                    "for consent unless --silent. Needs no admin rights.")
    p.add_argument("--silent", action="store_true", default=_SUPPRESS,
                   help="no prompts, no output (for scripts/GPO/Intune); exit code reports the result")
    p.add_argument("--key", metavar="TOKEN", default=_SUPPRESS,
                   help="license key to validate and store; an invalid key aborts the install")
    p.add_argument("--no-task", "--pause-repatch", dest="no_task", action="store_true", default=_SUPPRESS,
                   help="install the program (and key) but do not register the logon re-patch task")
    p.set_defaults(func=_cmd_install)

    p = sub.add_parser(
        "uninstall", help="remove the install, task and registry entry (restores the original voice module)",
        description="Remove what 'install' added. Restoring the original voice module needs no license.")
    p.add_argument("--silent", action="store_true", default=_SUPPRESS, help="no prompts, no output")
    p.add_argument("--keep-patch", action="store_true", default=_SUPPRESS,
                   help="do not restore the original Discord voice module")
    p.set_defaults(func=_cmd_uninstall)

    p = sub.add_parser(
        "repatch", help="re-apply the patch to every detected install (used by the logon task)",
        description="Patch every detected Discord install if licensed and not turned off by the user. "
                    "Exit 3 (quietly) without a valid license.")
    p.add_argument("--silent", action="store_true", default=_SUPPRESS, help="log only, print nothing")
    p.set_defaults(func=_cmd_repatch)


def main(argv: Sequence[str] | None = None) -> int:
    """Standalone entry (``python -m stereopatch.selfinstall``; also the pre-integration exe fallback)."""
    parser = argparse.ArgumentParser(prog="stereopatch", description=f"{APP_NAME} self-install commands")
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    register(sub)
    args = parser.parse_args(argv)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help()
        return EXIT_OK
    return int(func(args))


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
