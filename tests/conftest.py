"""Shared fixtures. Everything runs on temp dirs and synthetic bytes.

Safety nets (autouse):
* %LocalAppData% is pointed at an empty temp dir, so a buggy test can never see the real
  Discord install;
* ``process._run`` raises unless a test installs a fake, so no real process is listed or
  killed.
"""
from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

import make_fake_install as mfi  # noqa: E402
from stereopatch import discovery, process, signatures  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path_factory):
    empty = tmp_path_factory.mktemp("empty_local_app_data")
    monkeypatch.setenv("LOCALAPPDATA", str(empty))
    monkeypatch.delenv("STEREOPATCH_DEBUG", raising=False)

    def _no_real_processes(args, timeout=20.0):
        raise AssertionError(f"test tried to run a real process: {args!r}")

    monkeypatch.setattr(process, "_run", _no_real_processes)
    sys.modules.pop("stereopatch.gate", None)
    yield
    sys.modules.pop("stereopatch.gate", None)


@pytest.fixture
def fake(tmp_path):
    return mfi.build_fake_install(tmp_path / "lad")


@pytest.fixture
def install(fake):
    found = discovery.find_installs(fake.local_app_data)
    assert len(found) == 1
    return found[0]


@pytest.fixture
def sigs(fake):
    return [signatures.Signature.from_dict(d) for d in fake.signature_dicts]


@pytest.fixture
def sig_dir(tmp_path, monkeypatch, fake):
    """Packaged-signature directory replaced by one holding the synthetic signatures."""
    d = tmp_path / "sigs"
    mfi.write_signature_files(d, fake.signature_dicts)
    monkeypatch.setattr(signatures, "default_signature_dir", lambda: d)
    return d


@pytest.fixture
def env_install(fake, sig_dir, monkeypatch):
    """The fake install is what %LocalAppData% (and so discovery/app/cli) sees."""
    monkeypatch.setenv("LOCALAPPDATA", str(fake.local_app_data))
    return fake


class FakeSystem:
    """In-memory process table behind ``process._run`` (tasklist / taskkill)."""

    def __init__(self, processes=None):
        self.processes: list[tuple[str, int]] = list(processes or [])
        self.calls: list[list[str]] = []
        self.kill_works = True

    def run(self, args, timeout=20.0):
        self.calls.append(list(args))
        tool = Path(args[0]).name.lower()
        if tool == "tasklist.exe":
            out = "".join(f'"{n}","{p}","Console","1","10,000 K"\r\n' for n, p in self.processes)
            return subprocess.CompletedProcess(args, 0, out, "")
        if tool == "taskkill.exe":
            pids = {int(args[i + 1]) for i, a in enumerate(args) if a == "/PID"}
            if self.kill_works:
                self.processes = [(n, p) for n, p in self.processes if p not in pids]
            return subprocess.CompletedProcess(args, 0, "SUCCESS", "")
        raise AssertionError(f"unexpected command {args!r}")

    @property
    def kill_calls(self):
        return [c for c in self.calls if Path(c[0]).name.lower() == "taskkill.exe"]


@pytest.fixture
def procs(monkeypatch):
    system = FakeSystem()
    monkeypatch.setattr(process, "_run", system.run)
    return system


@pytest.fixture
def fake_gate():
    """Install a fake ``stereopatch.gate``; set ``.fail`` to make it refuse."""
    gate = types.ModuleType("stereopatch.gate")

    class LicenseError(Exception):
        pass

    gate.LicenseError = LicenseError
    gate.calls = []
    gate.fail = None

    def require_license(feature=None):
        gate.calls.append(feature)
        if gate.fail:
            raise LicenseError(gate.fail)
        return object()

    gate.require_license = require_license
    sys.modules["stereopatch.gate"] = gate
    return gate
