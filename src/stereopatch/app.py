"""Single facade used by the CLI, the GUI and packaging (see docs/CONTRACTS.md).

* ``run_patch`` is license-gated (lazy import of ``stereopatch.gate``).
* Restoring / disabling is *never* gated and never imports the gate: users can always
  undo the patch.
* The user's "turn it off" choice (``user_disabled``) survives restarts and Discord
  updates; unattended re-patching must check :func:`repatch_allowed`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable

from . import discovery, engine, jspatches, process, signatures
from .discovery import Install
from .engine import PatchReport, RestoreReport

__all__ = [
    "GateUnavailableError", "list_installs", "preview", "run_patch", "run_enable",
    "run_restore", "run_restore_report", "run_disable", "get_status",
    "is_user_disabled", "repatch_allowed",
]

Confirm = Callable[[], bool]


class GateUnavailableError(RuntimeError):
    """The licensing gate module could not be imported: refuse to patch (fail closed)."""


def list_installs() -> list[Install]:
    return discovery.find_installs()


def _features(features: Iterable[str] | None) -> set[str] | None:
    if features is None:
        return None
    if isinstance(features, str):
        features = features.split(",")
    return engine.normalize_features(features)


def preview(install: Install, features: Iterable[str] | None = None, *,
            only: Iterable[str] | str | None = None) -> PatchReport:
    """Read-only plan; needs no license."""
    return engine.plan(install, signatures.load_signatures(), _features(features), only=only,
                       js_patches=jspatches.JS_PATCHES)


def _close_if_running(confirm: Confirm | None) -> bool:
    """Close Discord if it is running. ``confirm=None`` means the caller already has the
    user's consent (CLI ``--yes``); otherwise ``confirm()`` must return True."""
    if not process.discord_running():
        return True
    return process.close_discord(confirm=confirm, assume_yes=confirm is None)


def run_patch(install: Install, features: Iterable[str] | None = None, *,
              close_discord: bool = False, dry_run: bool = False,
              confirm: Confirm | None = None,
              only: Iterable[str] | str | None = None) -> PatchReport:
    """Patch ``install``. Requires a valid license. An explicit call clears ``user_disabled``.

    No ``features``/``only`` = the default signature set (opt-in signatures such as the
    bitrate floor and noise suppression are left out). ``features`` selects every signature
    of those features; ``only`` selects exact signature ids and wins over ``features``."""
    try:
        from stereopatch.gate import require_license  # lazy: written by the licensing branch
    except ImportError as exc:
        raise GateUnavailableError(
            "licensing gate is unavailable; refusing to patch") from exc
    require_license()

    feats = _features(features)
    sigs = signatures.load_signatures()
    js = list(jspatches.JS_PATCHES)
    only_ids = engine.normalize_only(only, [*sigs, *js])
    selected = engine.select_signatures([*sigs, *js], feats, only_ids)
    for feature in sorted({s.feature for s in selected}):
        require_license(feature)

    if close_discord and not dry_run and not _close_if_running(confirm):
        return engine.blocked_report(
            install, engine.OUTCOME_DISCORD_RUNNING,
            "Discord is running and was not closed. Close it (including the tray icon) "
            "or allow the patcher to close it.", dry_run)

    report = engine.apply(install, sigs, feats, dry_run=dry_run, only=only_ids, js_patches=js)
    if not dry_run and report.outcome in (engine.OUTCOME_APPLIED, engine.OUTCOME_ALREADY,
                                          engine.OUTCOME_PARTIAL):
        engine.set_user_disabled(install, False)
    if report.outcome == engine.OUTCOME_LOCKED:
        pids = process.discord_running()
        if pids:
            report.error = (report.error or "") + f" (Discord is running: PIDs {pids})"
    return report


# "turn it back on" is simply an explicit patch
run_enable = run_patch


def run_purge(install: Install) -> list[Path]:
    """Remove the patcher's backup/manifest/state files for ``install`` (uninstall only).
    Needs no license; refuses while the module is still patched."""
    return engine.purge(install)


def run_restore_report(install: Install, *, close_discord: bool = False,
                       confirm: Confirm | None = None, disable: bool = True) -> RestoreReport:
    """Restore the original module. Needs no license. On success the install is marked
    ``user_disabled`` (so unattended re-patching stays off) unless ``disable=False``."""
    if close_discord and not _close_if_running(confirm):
        return RestoreReport(install, ok=False, outcome=engine.OUTCOME_DISCORD_RUNNING,
                             detail="Discord is running and was not closed.")
    rep = engine.restore_report(install)
    if not rep.ok and rep.outcome == "no_backup" and not _looks_patched(install):
        rep.ok, rep.outcome = True, "nothing_to_restore"
        rep.detail = "no backup, and the module does not look patched; nothing to restore"
    if rep.ok and disable:
        engine.set_user_disabled(install, True)
    return rep


def _looks_patched(install: Install) -> bool:
    try:
        state = engine.status(install, signatures.load_signatures(), jspatches.JS_PATCHES)["state"]
    except (signatures.SignatureError, OSError):
        return True  # cannot tell: do not claim it is clean
    return state in ("patched", "partial")


def run_restore(install: Install, *, close_discord: bool = False,
                confirm: Confirm | None = None) -> bool:
    return run_restore_report(install, close_discord=close_discord, confirm=confirm).ok


def run_disable(install: Install, close_discord: bool = False,
                confirm: Confirm | None = None) -> bool:
    """Turn the patch off and keep it off: restore the original module and record the
    user's choice even if the restore itself could not complete yet."""
    engine.set_user_disabled(install, True)
    return run_restore_report(install, close_discord=close_discord, confirm=confirm).ok


def get_status(install: Install) -> dict[str, Any]:
    try:
        sigs = signatures.load_signatures()
        err = None
    except signatures.SignatureError as exc:
        sigs, err = None, str(exc)
    st = engine.status(install, sigs, jspatches.JS_PATCHES)
    if err:
        st["signature_error"] = err
    return st


def is_user_disabled(install: Install) -> bool:
    return engine.is_user_disabled(install)


def repatch_allowed(install: Install) -> bool:
    """False when the user turned the patch off: unattended re-patching must skip it."""
    return not engine.is_user_disabled(install)
