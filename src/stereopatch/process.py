"""Find and (with consent only) close running Discord processes.

Nothing here ever kills a process unless the caller explicitly consents:
``confirm()`` returned True, or the caller passed ``assume_yes=True`` (the CLI's ``--yes``).
All process access goes through :func:`_run`, which tests replace with a fake.
"""
from __future__ import annotations

import csv
import io
import os
import subprocess
import sys
import time
from typing import Callable

# Processes that keep discord_voice.node loaded (Electron children share these names).
DISCORD_PROCESS_NAMES: tuple[str, ...] = ("Discord.exe", "DiscordPTB.exe", "DiscordCanary.exe")
# Auxiliary processes closed together with Discord (never counted as "Discord running").
HELPER_PROCESS_NAMES: tuple[str, ...] = ("DiscordHookHelper.exe", "DiscordHookHelper64.exe")

_CREATE_NO_WINDOW = 0x08000000


def _system_tool(name: str) -> str:
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    path = os.path.join(root, "System32", name)
    return path if os.path.exists(path) else name


def _run(args: list[str], timeout: float = 20.0) -> subprocess.CompletedProcess:
    """The single place that spawns subprocesses (monkeypatched in tests)."""
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = _CREATE_NO_WINDOW
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, check=False, **kwargs)


def parse_tasklist(text: str) -> list[tuple[str, int]]:
    """Parse ``tasklist /FO CSV /NH`` output into (image name, pid) pairs."""
    out: list[tuple[str, int]] = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) >= 2 and row[1].strip().isdigit():
            out.append((row[0].strip(), int(row[1])))
    return out


def list_processes() -> list[tuple[str, int]]:
    try:
        proc = _run([_system_tool("tasklist.exe"), "/FO", "CSV", "/NH"])
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_tasklist(proc.stdout or "")


def discord_running() -> list[int]:
    """PIDs of running Discord / PTB / Canary processes (empty when none)."""
    wanted = {n.lower() for n in DISCORD_PROCESS_NAMES}
    return sorted(pid for name, pid in list_processes() if name.lower() in wanted)


def close_discord(timeout: float = 10, confirm: Callable[[], bool] | None = None,
                  *, assume_yes: bool = False) -> bool:
    """Close Discord. Returns True when no Discord process is left afterwards.

    Without consent nothing is touched and False is returned (unless Discord is not
    running at all, which needs no consent). Consent means ``confirm()`` returned True or
    ``assume_yes`` is True.
    """
    if not discord_running():
        return True
    if not ((confirm is not None and confirm()) or assume_yes):
        return False

    names = {n.lower() for n in DISCORD_PROCESS_NAMES + HELPER_PROCESS_NAMES}
    pids = [pid for name, pid in list_processes() if name.lower() in names]
    if pids:
        args = [_system_tool("taskkill.exe"), "/F", "/T"]
        for pid in pids:
            args += ["/PID", str(pid)]
        try:
            _run(args)
        except (OSError, subprocess.SubprocessError):
            pass

    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        if not discord_running():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)
