"""Backend adapter between the GUI and the real stereopatch modules.

The GUI talks ONLY to ``stereopatch.app``, ``stereopatch.license`` and
``stereopatch.discovery`` (plus an optional read-only peek at
``stereopatch.signatures`` to show "unverified" tags). All imports are lazy and
guarded, so the window still starts when those modules do not exist yet; in
that case :func:`get_backend` hands out the demo backend instead.

Calls into ``app`` are made through :func:`call_filtered`, which only passes
keyword arguments the target function actually accepts. That keeps the GUI
working while the exact signatures in docs/CONTRACTS.md settle.
"""
from __future__ import annotations

import importlib
import inspect
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, List, Optional, Sequence

from .viewmodel import (
    BackendError,
    InstallInfo,
    InstallStatus,
    LicenseInfo,
    ReportInfo,
    license_from_result,
    normalize_status,
    signature_status_by_feature,
    summarize_report,
    FEATURE_KEYS,
)

Progress = Callable[[str], None]   # receives a step key: close/backup/patch/verify/scan/restore
Log = Callable[[str, str], None]   # (level, text)

REQUIRED_MODULES = ("app", "license", "discovery")


class Backend(ABC):
    """What the window needs; implemented by the real adapter and the demo."""

    name = "backend"
    demo = False

    @abstractmethod
    def list_installs(self) -> List[InstallInfo]: ...

    @abstractmethod
    def get_status(self, install: InstallInfo) -> InstallStatus: ...

    @abstractmethod
    def feature_signatures(self, install: Optional[InstallInfo] = None) -> Dict[str, str]:
        """feature key -> 'verified' | 'unverified' | 'missing'."""

    @abstractmethod
    def get_license(self) -> LicenseInfo: ...

    @abstractmethod
    def machine_id(self) -> str: ...

    @abstractmethod
    def activate(self, token: str) -> LicenseInfo:
        """Verify *token*; save it only if valid. Returns the verification outcome."""

    @abstractmethod
    def run_patch(self, install: InstallInfo, features: Sequence[str], *, dry_run: bool = False,
                  progress: Optional[Progress] = None, log: Optional[Log] = None) -> ReportInfo: ...

    @abstractmethod
    def run_enable(self, install: InstallInfo, features: Sequence[str], *,
                   progress: Optional[Progress] = None, log: Optional[Log] = None) -> ReportInfo:
        """Turn the patch back ON (licence required)."""

    @abstractmethod
    def run_disable(self, install: InstallInfo, *, progress: Optional[Progress] = None,
                    log: Optional[Log] = None) -> bool:
        """Turn the patch OFF: restore the original module. Never needs a licence."""

    @abstractmethod
    def run_restore(self, install: InstallInfo, *, progress: Optional[Progress] = None,
                    log: Optional[Log] = None) -> bool: ...

    def is_user_disabled(self, install: InstallInfo) -> bool:
        return self.get_status(install).user_disabled


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def _import(name: str):
    return importlib.import_module(f"stereopatch.{name}")


def real_modules_available() -> bool:
    """True when app, license and discovery all import cleanly."""
    try:
        for name in REQUIRED_MODULES:
            _import(name)
    except Exception:  # ImportError, or a half-written module raising anything
        return False
    return True


def call_filtered(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call *fn* passing only the keyword args its signature accepts."""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn(*args, **kwargs)
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(*args, **kwargs)
    accepted = {k: v for k, v in kwargs.items() if k in params}
    return fn(*args, **accepted)


def map_error(exc: BaseException) -> BackendError:
    """Translate whatever the core raised into a BackendError kind."""
    if isinstance(exc, BackendError):
        return exc
    name = type(exc).__name__.lower()
    msg = str(exc) or type(exc).__name__
    low = msg.lower()
    if "license" in name or "licence" in name:
        return BackendError(msg, "license")
    if "signature" in name or "ambiguous" in name or "nomatch" in name:
        return BackendError(msg, "signature")
    if "running" in name or "discord is running" in low:
        return BackendError(msg, "running")
    if isinstance(exc, (PermissionError, OSError)):
        return BackendError(msg, "io")
    return BackendError(msg, "other")


# --------------------------------------------------------------------------
# real backend
# --------------------------------------------------------------------------


class RealBackend(Backend):
    name = "stereopatch"
    demo = False

    # -- discovery / status ------------------------------------------------
    def list_installs(self) -> List[InstallInfo]:
        app = _import("app")
        out: List[InstallInfo] = []
        for inst in app.list_installs():
            out.append(InstallInfo(
                channel=str(getattr(inst, "channel", "Stable")),
                app_version=str(getattr(inst, "app_version", "")),
                root=str(getattr(inst, "root", "")),
                module_dir=str(getattr(inst, "module_dir", "")),
                handle=inst,
            ))
        return out

    def get_status(self, install: InstallInfo) -> InstallStatus:
        app = _import("app")
        try:
            return normalize_status(app.get_status(install.handle))
        except Exception as exc:
            raise map_error(exc) from exc

    def feature_signatures(self, install: Optional[InstallInfo] = None) -> Dict[str, str]:
        try:
            sigs = list(_import("signatures").load_signatures())
        except Exception:
            # Cannot tell: show everything as unverified rather than claiming trust.
            return {k: "unverified" for k in FEATURE_KEYS}
        if install is not None and install.app_version:
            sigs = [s for s in sigs
                    if not getattr(s, "builds", None) or install.app_version in s.builds]
        found = signature_status_by_feature(sigs)
        return {k: found.get(k, "missing") for k in FEATURE_KEYS}

    # -- licence -----------------------------------------------------------
    def get_license(self) -> LicenseInfo:
        lic = _import("license")
        try:
            return license_from_result(lic.current_license())
        except Exception as exc:
            return LicenseInfo(state="invalid", valid=False, reason=str(exc))

    def machine_id(self) -> str:
        return str(_import("license").machine_id())

    def activate(self, token: str) -> LicenseInfo:
        lic = _import("license")
        try:
            result = lic.verify_token(token)
        except Exception as exc:
            return LicenseInfo(state="invalid", valid=False, reason=str(exc) or "Malformed key")
        info = license_from_result(result)
        if not info.valid:
            if info.state == "none":     # a rejected paste is "invalid", not "not activated"
                info = LicenseInfo("invalid", False, info.licensee, info.expires, info.features, info.reason)
            return info
        try:
            lic.save_token(token)
        except Exception as exc:
            raise BackendError(f"Could not store the key: {exc}", "io") from exc
        return self.get_license()

    # -- actions -----------------------------------------------------------
    @staticmethod
    def _confirm_cb(progress: Optional[Progress], log: Optional[Log]) -> Callable[..., bool]:
        def confirm(*_a: Any, **_k: Any) -> bool:
            # core only asks right before it closes Discord; the GUI already
            # showed its own confirmation dialog, so answer yes and show the step.
            if progress:
                progress("close")
            if log:
                log("info", "Closing Discord\u2026")
            return True
        return confirm

    def run_patch(self, install, features, *, dry_run=False, progress=None, log=None) -> ReportInfo:
        app = _import("app")
        feats = set(features)
        try:
            if dry_run:
                if progress:
                    progress("scan")
                report = call_filtered(app.run_patch, install.handle, feats,
                                       close_discord=False, dry_run=True)
            else:
                confirm = self._confirm_cb(progress, log)
                if progress:
                    progress("backup")   # engine.apply always backs up before the first write
                    progress("patch")
                report = call_filtered(app.run_patch, install.handle, feats,
                                       close_discord=True, dry_run=False, confirm=confirm)
        except Exception as exc:
            raise map_error(exc) from exc
        return self._verify(install, report, dry_run, progress)

    def run_enable(self, install, features, *, progress=None, log=None) -> ReportInfo:
        app = _import("app")
        enable = getattr(app, "run_enable", None)
        if enable is None:                       # older core: enabling == patching
            return self.run_patch(install, features, progress=progress, log=log)
        feats = set(features)
        confirm = self._confirm_cb(progress, log)
        try:
            if progress:
                progress("backup")
                progress("patch")
            report = call_filtered(enable, install.handle, feats, close_discord=True, confirm=confirm)
        except Exception as exc:
            raise map_error(exc) from exc
        if report is None or isinstance(report, bool):
            return ReportInfo(ok=report is not False, dry_run=False,
                              summary="Patch enabled" if report is not False else "Could not enable the patch")
        return self._verify(install, report, False, progress)

    def run_disable(self, install, *, progress=None, log=None) -> bool:
        app = _import("app")
        confirm = self._confirm_cb(progress, log)
        try:
            result = call_filtered(app.run_disable, install.handle, close_discord=True, confirm=confirm)
            if progress:
                progress("restore")
        except AttributeError as exc:            # core without run_disable: plain restore
            if "run_disable" not in str(exc):
                raise map_error(exc) from exc
            return self.run_restore(install, progress=progress, log=log)
        except Exception as exc:
            raise map_error(exc) from exc
        if progress:
            progress("verify")
        return result is not False

    def run_restore(self, install, *, progress=None, log=None) -> bool:
        app = _import("app")
        try:
            if progress:
                progress("restore")
            result = call_filtered(app.run_restore, install.handle)
            if progress:
                progress("verify")
        except Exception as exc:
            raise map_error(exc) from exc
        return bool(result) if result is not None else True

    def _verify(self, install, report, dry_run, progress) -> ReportInfo:
        info = summarize_report(report, dry_run=dry_run)
        if progress:
            progress("verify")
        if info.ok and not dry_run:
            try:
                raw = self.get_status(install).raw
            except BackendError:
                raw = {}
            if "patched" in raw and not raw["patched"]:
                info.ok = False
                info.summary = "Patch ran but the module does not read as patched"
        return info


# --------------------------------------------------------------------------
# selection
# --------------------------------------------------------------------------


def get_backend(demo: bool = False, scenario: str = "licensed", delay: float = 0.6) -> Backend:
    """Real backend when available (and not forced to demo), else the demo."""
    if not demo and real_modules_available():
        return RealBackend()
    from .demo_backend import DemoBackend

    return DemoBackend(scenario=scenario, delay=delay, forced=demo)
