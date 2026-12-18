"""Demo backend: fake installs, licence states and patch progress.

Used by ``python -m stereopatch.gui --demo`` and as the automatic fallback when
the real ``app``/``license``/``discovery`` modules are not importable. It keeps
all state in memory: it never reads or writes the disk, never touches a real
Discord install and never closes a process.
"""
from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional, Sequence

from .backend import Backend
from .viewmodel import (
    ADVANCED_KEYS,
    BackendError,
    FEATURE_KEYS,
    InstallInfo,
    InstallStatus,
    LicenseInfo,
    ReportInfo,
    SigLine,
    clean_token,
    looks_like_token,
)

DEMO_MACHINE_ID = "9f3ac1d27be84506a1e0c93d7f52b8e4d60a1b7c4e93f2a85d0c61b7e8a4f219"
# Any well-formed token activates in the demo, this one is just a convenient sample.
DEMO_SAMPLE_TOKEN = "eyJ2IjoxLCJzdWIiOiJEZW1vIFVzZXIifQ.ZGVtby1zaWduYXR1cmUtbm90LXJlYWw"

SCENARIOS = {
    "licensed": "Licensed, Discord Stable + PTB not patched",
    "active": "Licensed, patch active on Stable",
    "off": "Licensed, patch turned off (original restored)",
    "update": "Licensed, Discord updated: patch needed again",
    "custom": "Licensed, only the advanced features are applied (custom set)",
    "unlicensed": "No licence activated (Patch locked)",
    "expired": "Licence expired",
    "invalid": "Invalid licence",
    "nodiscord": "No Discord installation found",
}

_FAR_FUTURE = 1_893_456_000  # 2030-01-01

# like the real signatures: everything is unverified until a human confirmed it by ear
_SIG_STATUS = {k: "unverified" for k in FEATURE_KEYS}


def _installs() -> List[InstallInfo]:
    base = r"C:\Users\demo\AppData\Local"
    return [
        InstallInfo("Stable", "1.0.9274", rf"{base}\Discord",
                    rf"{base}\Discord\app-1.0.9274\modules\discord_voice-1\discord_voice", handle="demo-stable"),
        InstallInfo("PTB", "1.0.1141", rf"{base}\DiscordPTB",
                    rf"{base}\DiscordPTB\app-1.0.1141\modules\discord_voice-3\discord_voice", handle="demo-ptb"),
    ]


class DemoBackend(Backend):
    name = "demo"
    demo = True

    def __init__(self, scenario: str = "licensed", delay: float = 0.6, forced: bool = True):
        self.delay = delay
        self.forced = forced
        self.scenario = "licensed"
        self._lock = threading.Lock()
        self._state: Dict[str, Dict[str, bool]] = {}
        self._license = LicenseInfo()
        self._installs: List[InstallInfo] = []
        self.set_scenario(scenario)

    # -- scenario control (used by the demo selector and tests) -------------
    def set_scenario(self, scenario: str) -> None:
        if scenario not in SCENARIOS:
            raise ValueError(f"unknown scenario {scenario!r}; choose from {', '.join(SCENARIOS)}")
        with self._lock:
            self.scenario = scenario
            self._installs = [] if scenario == "nodiscord" else _installs()
            self._state = {i.key: dict(patched=False, backup_present=False,
                                       user_disabled=False, update_needed=False)
                           for i in self._installs}
            first = self._state.get(self._installs[0].key) if self._installs else None
            if first is not None:
                if scenario == "active":
                    first.update(patched=True, backup_present=True)
                elif scenario == "off":
                    first.update(user_disabled=True, backup_present=True)
                elif scenario == "update":
                    first.update(update_needed=True, backup_present=True)
                elif scenario == "custom":
                    first.update(backup_present=True, state="partial", features=("bitrate",))
            self._license = {
                "expired": LicenseInfo("expired", False, "Demo User", int(time.time()) - 86400 * 9,
                                       (), "License expired"),
                "invalid": LicenseInfo("invalid", False, None, 0, (), "Key is for a different machine"),
                "unlicensed": LicenseInfo("none", False, None, 0, (), "No license installed"),
            }.get(scenario, LicenseInfo("licensed", True, "Demo User", _FAR_FUTURE,
                                        FEATURE_KEYS, "Demo licence"))

    # -- helpers --------------------------------------------------------------
    def _sleep(self, factor: float = 1.0) -> None:
        if self.delay > 0:
            time.sleep(self.delay * factor)

    def _require_licence(self) -> None:
        if not self._license.valid:
            raise BackendError("A valid license is required to patch.", "license")

    # -- Backend API ------------------------------------------------------------
    def list_installs(self) -> List[InstallInfo]:
        self._sleep(0.2)
        with self._lock:
            return list(self._installs)

    def get_status(self, install: InstallInfo) -> InstallStatus:
        with self._lock:
            s = dict(self._state.get(install.key, {}))
        applied = tuple(s.pop("features", ()) or ())
        raw = dict(s, demo=True)
        if s.get("state") == "partial":
            raw["signatures"] = {f"demo-{k}": ("applied" if k in applied else "skipped") for k in FEATURE_KEYS}
        return InstallStatus(raw=raw, **s)

    def feature_signatures(self, install: Optional[InstallInfo] = None) -> Dict[str, str]:
        return dict(_SIG_STATUS)

    def get_license(self) -> LicenseInfo:
        with self._lock:
            return self._license

    def machine_id(self) -> str:
        return DEMO_MACHINE_ID

    def activate(self, token: str) -> LicenseInfo:
        self._sleep(0.8)
        token = clean_token(token)
        if not looks_like_token(token):
            return LicenseInfo("invalid", False, None, 0, (), "That does not look like a license key")
        if "bad" in token.lower():
            return LicenseInfo("invalid", False, None, 0, (), "Signature check failed")
        with self._lock:
            self._license = LicenseInfo("licensed", True, "Demo User", _FAR_FUTURE, FEATURE_KEYS,
                                        "Demo licence (in memory only)")
            return self._license

    def _steps(self, progress, keys: Sequence[str]) -> None:
        for k in keys:
            if progress:
                progress(k)
            self._sleep()

    def run_patch(self, install, features, *, dry_run=False, progress=None, log=None) -> ReportInfo:
        self._require_licence()
        feats = [f for f in features if f in FEATURE_KEYS]
        if not feats:
            raise BackendError("Select at least one feature.", "other")
        lines = [SigLine(f"demo-{f}", "applied", "demo: no bytes written") for f in feats]
        only_advanced = all(f in ADVANCED_KEYS for f in feats)
        if dry_run:
            self._steps(progress, ["scan", "verify"])
            return ReportInfo(True, True, f"Dry run: {len(lines)} change(s) would be applied, 0 already in place",
                              lines, "A1B2C3D4", "", "", outcome="applied")
        self._steps(progress, ["close", "backup", "patch", "verify"])
        with self._lock:
            st = self._state.setdefault(install.key, {})
            st.update(patched=not only_advanced, backup_present=True, user_disabled=False, update_needed=False,
                      state="partial" if only_advanced else "", features=tuple(feats))
        return ReportInfo(True, False, f"{len(lines)} change(s) applied, 0 already in place", lines,
                          "A1B2C3D4", "E5F6A7B8", install.module_dir + r"\discord_voice.node.stereopatch.bak",
                          outcome="applied")

    def run_enable(self, install, features, *, progress=None, log=None) -> ReportInfo:
        return self.run_patch(install, features, progress=progress, log=log)

    def run_disable(self, install, *, progress=None, log=None) -> bool:
        # NOTE: deliberately no licence check: turning OFF must always work.
        self._steps(progress, ["close", "restore", "verify"])
        with self._lock:
            st = self._state.setdefault(install.key, {})
            st.update(patched=False, user_disabled=True, update_needed=False, state="", features=())
        return True

    def run_restore(self, install, *, progress=None, log=None) -> bool:
        self._steps(progress, ["restore", "verify"])
        with self._lock:
            st = self._state.setdefault(install.key, {})
            st.update(patched=False, update_needed=False, user_disabled=True, state="", features=())
        return True

    def is_user_disabled(self, install: InstallInfo) -> bool:
        with self._lock:
            return bool(self._state.get(install.key, {}).get("user_disabled", False))
