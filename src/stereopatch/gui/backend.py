"""Backend adapter between the GUI and the real stereopatch modules.

The GUI talks ONLY to ``stereopatch.app``, ``stereopatch.license`` and
``stereopatch.discovery`` (plus a read-only peek at ``stereopatch.signatures`` to
resolve which signature ids each toggle stands for and to show "unverified" tags).
All imports are lazy and guarded, so the window still starts when those modules
are missing; in that case :func:`get_backend` hands out the demo backend instead.

Toggles -> signatures: the basic toggles (stereo, highpass, gain) select the
*default* signatures of their feature; the advanced, opt-in toggles (bitrate
floor, noise suppression) select the ``default: false`` signatures. The GUI always
passes exact signature ids (``only=``), because ``features=`` would also pull in
every opt-in signature of that feature (e.g. noise suppression with "gain").

Calls into ``app`` are made through :func:`call_filtered`, which only passes
keyword arguments the target function actually accepts.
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
    restore_message,
    signature_ids,
    signature_status_by_key,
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
    """Translate whatever the core raised into a BackendError kind with a friendly message."""
    if isinstance(exc, BackendError):
        return exc
    name = type(exc).__name__.lower()
    msg = str(exc) or type(exc).__name__
    low = msg.lower()
    if "gateunavailable" in name:         # app.GateUnavailableError: licensing component missing (fail closed)
        return BackendError("The licensing component is missing from this installation, so patching is "
                            "refused for safety. Reinstall StereoPatch. Turning the patch off still works.",
                            "other")
    if "licenseerror" in name or "licenceerror" in name:   # gate.LicenseError(reason)
        return BackendError(str(getattr(exc, "reason", "") or msg), "license")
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

    @staticmethod
    def _load_signatures() -> List[Any]:
        sigs = list(_import("signatures").load_signatures())
        try:    # the index.js hook rides with the stereo / bitrate toggles
            sigs.extend(_import("jspatches").JS_PATCHES)
        except Exception:
            pass
        return sigs

    def feature_signatures(self, install: Optional[InstallInfo] = None) -> Dict[str, str]:
        try:
            sigs = self._load_signatures()
        except Exception:
            # Cannot tell: show everything as unverified rather than claiming trust.
            return {k: "unverified" for k in FEATURE_KEYS}
        found = signature_status_by_key(sigs, install.app_version if install else None)
        return {k: found.get(k, "missing") for k in FEATURE_KEYS}

    def signature_ids(self, install: InstallInfo, features: Sequence[str]) -> List[str]:
        """Exact signature ids for the selected toggle keys on this Discord build."""
        try:
            sigs = self._load_signatures()
        except Exception as exc:
            raise BackendError(f"The patch signatures could not be loaded: {exc}", "signature") from exc
        ids: List[str] = []
        for key in features:
            if key in FEATURE_KEYS:
                for sid in signature_ids(key, sigs, install.app_version):
                    if sid not in ids:
                        ids.append(sid)
        return ids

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
        only = self.signature_ids(install, features)
        if not only:
            return ReportInfo(ok=False, dry_run=dry_run, kind="signature", outcome="no_signatures",
                              summary="There are no patch signatures for this Discord build and these "
                                      "options, so nothing can be applied.")
        try:
            if dry_run:
                if progress:
                    progress("scan")
                report = call_filtered(app.run_patch, install.handle, None, close_discord=False,
                                       dry_run=True, only=only)
            else:
                confirm = self._confirm_cb(progress, log)
                if progress:
                    progress("backup")   # engine.apply always backs up before the first write
                    progress("patch")
                report = call_filtered(app.run_patch, install.handle, None, close_discord=True,
                                       dry_run=False, confirm=confirm, only=only)
        except Exception as exc:
            raise map_error(exc) from exc
        return self._verify(install, report, dry_run, progress)

    def run_enable(self, install, features, *, progress=None, log=None) -> ReportInfo:
        """Turn the patch back ON. The core defines ``run_enable = run_patch``, so this is a patch."""
        return self.run_patch(install, features, dry_run=False, progress=progress, log=log)

    def run_disable(self, install, *, progress=None, log=None) -> bool:
        """Turn the patch OFF (restore + remember the choice). Never needs a licence."""
        app = _import("app")
        confirm = self._confirm_cb(progress, log)
        try:
            if progress:
                progress("restore")
            ok = call_filtered(app.run_disable, install.handle, close_discord=True, confirm=confirm)
        except AttributeError as exc:            # core without run_disable: plain restore
            if "run_disable" not in str(exc):
                raise map_error(exc) from exc
            return self.run_restore(install, progress=progress, log=log)
        except Exception as exc:
            raise map_error(exc) from exc
        if ok is False:
            # run_disable only returns a bool; ask for the reason (this repeats the same restore)
            self._raise_restore_failure(app, install, confirm)
        if progress:
            progress("verify")
        return True

    def run_restore(self, install, *, progress=None, log=None) -> bool:
        """Put the original module back. Never needs a licence."""
        app = _import("app")
        confirm = self._confirm_cb(progress, log)
        try:
            if progress:
                progress("restore")
            report = call_filtered(app.run_restore_report, install.handle, close_discord=True, confirm=confirm)
        except AttributeError as exc:
            if "run_restore_report" not in str(exc):
                raise map_error(exc) from exc
            result = call_filtered(app.run_restore, install.handle, close_discord=True, confirm=confirm)
            return bool(result) if result is not None else True
        except Exception as exc:
            raise map_error(exc) from exc
        if not getattr(report, "ok", True):
            msg, kind = restore_message(str(getattr(report, "outcome", "")), str(getattr(report, "detail", "")))
            raise BackendError(msg, kind)
        if progress:
            progress("verify")
        return True

    def _raise_restore_failure(self, app, install, confirm) -> None:
        try:
            report = call_filtered(app.run_restore_report, install.handle, close_discord=True, confirm=confirm)
        except Exception as exc:
            raise map_error(exc) from exc
        if getattr(report, "ok", False):
            return
        msg, kind = restore_message(str(getattr(report, "outcome", "")), str(getattr(report, "detail", "")))
        raise BackendError(msg, kind)

    def _verify(self, install, report, dry_run, progress) -> ReportInfo:
        info = summarize_report(report, dry_run=dry_run)
        if progress:
            progress("verify")
        if info.ok and not dry_run:
            try:
                raw = self.get_status(install).raw
            except BackendError:
                raw = {}
            state = raw.get("state")
            if state is not None:        # real core: partial is fine (deliberate subset / advanced-only)
                unpatched = state in ("original", "missing", "update_needed")
            else:
                unpatched = "patched" in raw and not raw["patched"]
            if unpatched:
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
