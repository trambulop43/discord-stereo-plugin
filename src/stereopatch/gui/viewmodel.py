"""Display-free view-model layer: data types and pure state functions.

Everything the window needs to *decide* (what the status pill says, which
buttons are enabled, how a licence is described...) lives here so it can be
unit tested without a display. Window code only renders the results.
"""
from __future__ import annotations

import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Deque, Dict, Iterable, List, Optional, Tuple

# --------------------------------------------------------------------------
# Data types
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class InstallInfo:
    channel: str            # "Stable" | "PTB" | "Canary"
    app_version: str
    root: str
    module_dir: str
    handle: Any = None      # the backend's own object (real ``discovery.Install``)

    @property
    def title(self) -> str:
        return f"Discord {self.channel}"

    @property
    def key(self) -> str:
        return f"{self.channel}:{self.module_dir}"


@dataclass(frozen=True)
class InstallStatus:
    patched: bool = False
    backup_present: bool = False
    user_disabled: bool = False
    update_needed: bool = False
    state: str = ""                 # core state: missing|patched|partial|original|update_needed|unknown ("" = n/a)
    raw: Dict[str, Any] = field(default_factory=dict, compare=False, hash=False)

    @property
    def partial(self) -> bool:
        return self.state == "partial"

    @property
    def broken(self) -> bool:
        """Partial *and* some signature no longer matches (as opposed to a deliberate subset)."""
        sigs = self.raw.get("signatures") if isinstance(self.raw, dict) else None
        if not isinstance(sigs, dict):
            return self.partial
        return self.partial and any(v in ("no_match", "ambiguous") for v in sigs.values())

    @property
    def custom_set(self) -> bool:
        """Partial because only some features were applied on purpose (e.g. advanced-only)."""
        return self.partial and not self.broken

    @property
    def missing(self) -> bool:
        return self.state == "missing"


@dataclass(frozen=True)
class LicenseInfo:
    state: str = "none"             # licensed | none | expired | invalid
    valid: bool = False
    licensee: Optional[str] = None
    expires: int = 0                # unix time, 0 = never
    features: Tuple[str, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class FeatureInfo:
    key: str
    label: str
    description: str
    tooltip: str
    signature: str = "missing"      # verified | unverified | missing
    group: str = "basic"            # basic | advanced (opt-in, off by default)
    default_on: bool = True


@dataclass
class SigLine:
    sig_id: str
    status: str                     # applied | already | no_match | ambiguous | skipped
    detail: str = ""


@dataclass
class ReportInfo:
    ok: bool
    dry_run: bool
    summary: str
    results: List[SigLine] = field(default_factory=list)
    sha_before: str = ""
    sha_after: str = ""
    backup: str = ""
    outcome: str = ""               # core PatchReport.outcome (applied|already|partial|...) when known
    kind: str = ""                  # '' | license | running | signature | io | other: what went wrong


@dataclass(frozen=True)
class Pill:
    text: str
    tone: str   # ok | warn | error | accent | info | neutral | muted


@dataclass(frozen=True)
class InstallState:
    code: str          # active | off | update | unpatched | locked
    pill: Pill
    active: bool       # master switch position


@dataclass(frozen=True)
class Controls:
    master_enabled: bool
    patch_enabled: bool
    patch_label: str
    dry_run_enabled: bool
    restore_enabled: bool
    show_activate: bool


class BackendError(Exception):
    """Raised by backends with a *kind* the window can react to."""

    def __init__(self, message: str, kind: str = "other"):
        super().__init__(message)
        self.kind = kind    # license | signature | running | io | other


# --------------------------------------------------------------------------
# Features
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class FeatureDef:
    key: str            # GUI toggle key
    label: str
    description: str
    tooltip: str
    feature: str        # signature ``feature`` this toggle maps onto
    opt_in: bool        # True: signatures with ``default: false`` (never applied unless asked for)
    group: str = "basic"

    @property
    def default_on(self) -> bool:
        return self.group == "basic"

    def matches(self, sig: Any) -> bool:
        """Does signature object *sig* (``.feature``, ``.default``) belong to this toggle?"""
        if getattr(sig, "feature", None) != self.feature:
            return False
        return bool(getattr(sig, "default", True)) != self.opt_in


FEATURE_DEFS: Tuple[FeatureDef, ...] = (
    FeatureDef("stereo", "Stereo",
               "Send true two-channel audio instead of a mono downmix.",
               "Makes Discord's voice encoder keep both channels. Needed for left/right separation.",
               "stereo", False),
    FeatureDef("highpass", "Remove high-pass filter",
               "Keep bass and low voice frequencies below 100 Hz.",
               "Disables the filter that cuts everything below roughly 100 Hz from your microphone.",
               "highpass", False),
    FeatureDef("gain", "Disable gain control",
               "Stop automatic level adjustment so loudness stays natural.",
               "Turns off automatic gain control so quiet passages are not pumped up and loud ones squashed.",
               "gain", False),
    FeatureDef("bitrate", "Force 384 kbps bitrate",
               "Keeps the voice encoder at 384 kbps or more. Uses a lot of upload bandwidth.",
               "Raises the encoder's lower bound to 384 kbps, so everything you send is encoded at 384 kbps "
               "at least (Discord's normal limit is 64 kbps). Great for music; costs roughly six times the "
               "upload bandwidth and may stutter on a slow connection.",
               "bitrate", True, "advanced"),
    FeatureDef("noise", "Disable noise suppression",
               "Turn off Discord's built-in noise suppression so the signal stays raw.",
               "Switches off the noise suppressor inside Discord's audio processing. Background noise will no "
               "longer be filtered, so use a clean microphone.",
               "gain", True, "advanced"),
)
FEATURES: Tuple[Tuple[str, str, str, str], ...] = tuple((d.key, d.label, d.description, d.tooltip)
                                                        for d in FEATURE_DEFS)
FEATURE_KEYS = tuple(d.key for d in FEATURE_DEFS)
BASIC_KEYS = tuple(d.key for d in FEATURE_DEFS if d.group == "basic")
ADVANCED_KEYS = tuple(d.key for d in FEATURE_DEFS if d.group == "advanced")
_DEFS = {d.key: d for d in FEATURE_DEFS}
ADVANCED_NOTE = ("Optional and off by default. These change the audio everyone in the call hears from you. "
                 "Forcing 384 kbps sets a 384 kbps upload floor, which uses a lot more bandwidth.")


def build_features(signature_status: Dict[str, str]) -> List[FeatureInfo]:
    """FeatureInfo list in display order; unknown features default to 'missing'."""
    return [
        FeatureInfo(d.key, d.label, d.description, d.tooltip, signature_status.get(d.key, "missing"),
                    d.group, d.default_on)
        for d in FEATURE_DEFS
    ]


def _build_ok(sig: Any, app_version: Optional[str]) -> bool:
    builds = tuple(getattr(sig, "builds", ()) or ())
    return not builds or not app_version or app_version in builds


def signature_ids(key: str, signatures: Iterable[Any], app_version: Optional[str] = None) -> List[str]:
    """Signature ids behind toggle *key* for this Discord build (what ``only=`` receives)."""
    d = _DEFS[key]
    return [str(sig.id) for sig in signatures if d.matches(sig) and _build_ok(sig, app_version)]


def signature_status_by_key(signatures: Iterable[Any], app_version: Optional[str] = None) -> Dict[str, str]:
    """Per toggle key: 'verified' | 'unverified' (any unverified signature wins) | absent = missing."""
    sigs = list(signatures)
    out: Dict[str, str] = {}
    for d in FEATURE_DEFS:
        mine = [s for s in sigs if d.matches(s) and _build_ok(s, app_version)]
        if mine:
            allv = all(str(getattr(s, "status", "unverified")).lower() == "verified" for s in mine)
            out[d.key] = "verified" if allv else "unverified"
    return out


def signature_status_by_feature(signatures: Iterable[Any]) -> Dict[str, str]:
    """Collapse signature objects (``.feature``, ``.status``) per feature.

    Any unverified signature makes the whole feature 'unverified'.
    """
    out: Dict[str, str] = {}
    for sig in signatures:
        feature = getattr(sig, "feature", None)
        status = str(getattr(sig, "status", "unverified")).lower()
        if not feature:
            continue
        status = "verified" if status == "verified" else "unverified"
        prev = out.get(feature)
        out[feature] = "unverified" if "unverified" in (prev, status) else "verified"
    return out


# --------------------------------------------------------------------------
# Paths / text
# --------------------------------------------------------------------------


def shorten_path(path: str, max_chars: int = 54) -> str:
    """Shorten a path from the left, keeping the drive-less tail readable."""
    path = str(path)
    if len(path) <= max_chars:
        return path
    parts = re.split(r"[\\/]+", path)
    sep = "\\" if "\\" in path else "/"
    tail: List[str] = []
    total = 1  # leading ellipsis
    for part in reversed(parts):
        extra = len(part) + 1
        if total + extra > max_chars and tail:
            break
        tail.append(part)
        total += extra
    return "\u2026" + sep + sep.join(reversed(tail))


def format_machine_id(mid: str, group: int = 8, per_line: int = 4) -> str:
    """Group a machine id for reading (display only; copy uses the raw id)."""
    mid = (mid or "").strip()
    if not mid:
        return "unavailable"
    chunks = [mid[i:i + group] for i in range(0, len(mid), group)]
    lines = [" ".join(chunks[i:i + per_line]) for i in range(0, len(chunks), per_line)]
    return "\n".join(lines)


def format_expiry(expires: int, now: Optional[float] = None) -> str:
    if not expires:
        return "never expires"
    when = datetime.fromtimestamp(expires)
    text = f"{when.day} {when:%b %Y}"
    now = time.time() if now is None else now
    if expires >= now:
        days = int((expires - now) // 86400)
        if days <= 30:
            return f"expires {text} ({days}d left)"
    return f"expires {text}" if expires >= now else f"expired {text}"


# --------------------------------------------------------------------------
# Licence
# --------------------------------------------------------------------------


def classify_license(valid: bool, reason: str, expires: int = 0, now: Optional[float] = None) -> str:
    """Map a verification outcome onto licensed | none | expired | invalid."""
    if valid:
        return "licensed"
    r = (reason or "").lower()
    if "expire" in r:
        return "expired"
    if any(w in r for w in ("no license", "no key", "missing", "not found", "not activated",
                            "no token", "not installed", "absent", "none")):
        return "none"
    if expires and (now if now is not None else time.time()) > expires and "sig" not in r:
        return "expired"
    return "invalid"


def license_from_result(result: Any, now: Optional[float] = None) -> LicenseInfo:
    """Adapt ``license.LicenseResult`` (duck-typed) to :class:`LicenseInfo`."""
    valid = bool(getattr(result, "valid", False))
    reason = str(getattr(result, "reason", "") or "")
    expires = int(getattr(result, "expires", 0) or 0)
    return LicenseInfo(
        state=classify_license(valid, reason, expires, now),
        valid=valid,
        licensee=getattr(result, "licensee", None),
        expires=expires,
        features=tuple(getattr(result, "features", ()) or ()),
        reason=reason,
    )


def license_badge(info: LicenseInfo, now: Optional[float] = None) -> Pill:
    if info.state == "licensed":
        who = info.licensee or "this machine"
        return Pill(f"Licensed to {who} \u00b7 {format_expiry(info.expires, now)}", "ok")
    if info.state == "expired":
        return Pill("Expired", "warn")
    if info.state == "invalid":
        return Pill("Invalid", "error")
    return Pill("Not activated", "muted")


def license_headline(info: LicenseInfo) -> Tuple[str, str]:
    """(title, detail) for the big state card on the License page."""
    if info.state == "licensed":
        return ("You're licensed", info.reason or "Patching is unlocked on this machine.")
    if info.state == "expired":
        return ("License expired", "Ask the developer for a renewed key. Restore still works.")
    if info.state == "invalid":
        return ("License not valid", info.reason or "This key is not valid for this machine.")
    return ("Not activated", "Patching is locked until a developer-issued key is activated. "
                             "Restore always works.")


def clean_token(text: str) -> str:
    """Strip whitespace, quotes and line breaks a paste may have picked up."""
    return re.sub(r"\s+", "", (text or "")).strip("\"'`")


def looks_like_token(text: str) -> bool:
    t = clean_token(text)
    return t.count(".") == 1 and all(t.split(".")) and len(t) >= 24


# --------------------------------------------------------------------------
# Install state / controls
# --------------------------------------------------------------------------


def _first(raw: Dict[str, Any], *keys: str, default: Any = False) -> Any:
    for k in keys:
        if k in raw and raw[k] is not None:
            return raw[k]
    return default


def normalize_status(raw: Optional[Dict[str, Any]]) -> InstallStatus:
    """Tolerantly read ``app.get_status`` output (key names vary a little)."""
    raw = dict(raw or {})
    state = str(raw.get("state") or "")
    return InstallStatus(
        patched=bool(_first(raw, "patched", "is_patched")) or state == "patched",
        backup_present=bool(_first(raw, "backup_present", "backup", "has_backup", "backup_exists")),
        user_disabled=bool(_first(raw, "user_disabled", "disabled")),
        update_needed=bool(_first(raw, "update_needed", "needs_update", "stale")) or state == "update_needed",
        state=state,
        raw=raw,
    )


def install_state(status: InstallStatus, licensed: bool) -> InstallState:
    """What the card pill says and where the master switch sits."""
    if status.patched or status.custom_set:
        label = "Active" if status.patched else "Active \u00b7 custom set"
        if status.user_disabled:    # the user asked for OFF but the restore could not finish (file in use...)
            return InstallState("active", Pill("Still patched \u00b7 off pending", "warn"), True)
        return InstallState("active", Pill(label, "ok"), True)
    if status.user_disabled:
        if status.partial:
            return InstallState("partial", Pill("Partly patched \u00b7 off pending", "warn"), True)
        return InstallState("off", Pill("Off \u00b7 original restored", "muted"), False)
    if status.partial:
        return InstallState("partial", Pill("Partly patched", "warn"), True)
    if status.update_needed:
        return InstallState("update", Pill("Update needed", "warn"), False)
    if status.missing:
        return InstallState("missing", Pill("Voice module missing", "error"), False)
    if not licensed:
        return InstallState("locked", Pill("Locked", "accent"), False)
    return InstallState("unpatched", Pill("Not patched", "neutral"), False)


def patch_controls(state: InstallState, licensed: bool, busy: bool, has_install: bool) -> Controls:
    """Which controls are live. Restore / turning OFF never need a licence."""
    can_patch = has_install and licensed and not busy and state.code != "missing"
    if state.code == "active":
        label = "Re-apply patch"
    elif state.code == "partial":
        label = "Complete patch"
    elif state.code == "update":
        label = "Patch new version"
    else:
        label = "Patch Discord"
    master_enabled = has_install and not busy        # OFF path is never licence-gated
    return Controls(
        master_enabled=master_enabled,
        patch_enabled=can_patch,
        patch_label=label,
        dry_run_enabled=can_patch,
        restore_enabled=has_install and not busy,
        show_activate=has_install and not licensed,
    )


# --------------------------------------------------------------------------
# Patch progress
# --------------------------------------------------------------------------

STEP_LABELS = {
    "close": "Closing Discord",
    "backup": "Backing up",
    "patch": "Patching",
    "verify": "Verifying",
    "scan": "Scanning",
    "restore": "Restoring original",
    "done": "Done",
}


def steps_for(action: str, dry_run: bool = False) -> List[str]:
    if action == "patch":
        return ["scan", "verify"] if dry_run else ["close", "backup", "patch", "verify"]
    if action in ("restore", "disable"):
        return ["close", "restore", "verify"]
    return ["scan"]


_BAD = {"no_match", "ambiguous"}

# PatchReport.outcome -> (error kind, friendly sentence). {n} placeholders are filled in below.
_OUTCOME_KIND = {
    "partial": "signature", "signature_problem": "signature", "no_signatures": "other",
    "locked": "running", "discord_running": "running", "error": "other",
}


def outcome_message(outcome: str, error: str = "", applied: int = 0, already: int = 0, bad: int = 0,
                    dry_run: bool = False) -> str:
    """One friendly sentence for a core outcome (never a traceback or an internal word)."""
    err = (error or "").strip()
    if outcome == "applied":
        if dry_run:
            return f"Dry run: {applied} change(s) would be applied, {already} already in place"
        return f"{applied} change(s) applied, {already} already in place"
    if outcome == "already":
        return "Already patched: nothing to change" if not dry_run else "Dry run: already patched, nothing to change"
    if outcome == "partial":
        return (f"Only part of the patch fit this Discord build: {applied} change(s) applied, {bad} did not match. "
                "Turn the patch off to go back to the original.")
    if outcome == "signature_problem":
        return ("This Discord build is not supported yet: the patch pattern did not match exactly once, "
                "so nothing was written.")
    if outcome == "no_signatures":
        return "Nothing was selected to patch. Turn on at least one feature."
    if outcome == "locked":
        return "Discord's voice module is in use. Close Discord completely (also from the tray icon) and try again."
    if outcome == "discord_running":
        return "Discord is still running and was not closed. Close it, including the tray icon, and try again."
    if outcome == "error":
        return err or "Something went wrong while patching. Nothing unsafe was written."
    return err or "Nothing to do"


def summarize_report(report: Any, dry_run: bool = False) -> ReportInfo:
    """Adapt ``engine.PatchReport`` (duck-typed) to :class:`ReportInfo`."""
    lines: List[SigLine] = []
    for r in getattr(report, "results", []) or []:
        lines.append(SigLine(str(getattr(r, "sig_id", "?")), str(getattr(r, "status", "?")),
                             str(getattr(r, "detail", "") or "")))
    counts: Dict[str, int] = {}
    for ln in lines:
        counts[ln.status] = counts.get(ln.status, 0) + 1
    bad = sum(counts.get(s, 0) for s in _BAD)
    applied = counts.get("applied", 0)
    already = counts.get("already", 0)
    is_dry = dry_run or bool(getattr(report, "dry_run", False))
    outcome = str(getattr(report, "outcome", "") or "")
    kind = ""
    if outcome:
        ok = outcome in ("applied", "already")
        summary = outcome_message(outcome, str(getattr(report, "error", "") or ""), applied, already, bad, is_dry)
        if not ok:
            kind = _OUTCOME_KIND.get(outcome, "other")
    else:                                   # reports from older/other cores: judge by the signature lines
        ok = bad == 0 and bool(lines)
        if not lines:
            summary = "Nothing to do"
        elif bad:
            summary = f"{bad} signature(s) did not match; nothing unsafe was written"
            kind = "signature"
        elif is_dry:
            summary = f"Dry run: {applied} change(s) would be applied, {already} already in place"
        else:
            summary = f"{applied} change(s) applied, {already} already in place"
    backup = getattr(report, "backup", None)
    return ReportInfo(
        ok=ok,
        dry_run=is_dry,
        summary=summary,
        results=lines,
        sha_before=str(getattr(report, "sha_before", "") or ""),
        sha_after=str(getattr(report, "sha_after", "") or ""),
        backup=str(backup) if backup else "",
        outcome=outcome,
        kind=kind,
    )


_HEADLINES: Dict[str, Tuple[str, str]] = {
    "already": ("Already patched", "ok"),
    "partial": ("Patched partly", "warn"),
    "no_signatures": ("Nothing to patch for this build", "warn"),
    "signature_problem": ("Build not supported", "error"),
    "locked": ("Voice module is locked", "warn"),
    "discord_running": ("Discord is still running", "warn"),
    "error": ("Patch did not complete", "error"),
}


def report_headline(report: ReportInfo, patched_title: str = "Patched") -> Tuple[str, str]:
    """(toast title, tone) for a finished patch / dry run."""
    if report.ok:
        if report.dry_run:
            return "Dry run complete", "info"
        return _HEADLINES["already"] if report.outcome == "already" else (patched_title, "ok")
    if report.outcome in _HEADLINES:
        return _HEADLINES[report.outcome]
    return {"license": ("License required", "warn"), "running": ("Discord is still running", "warn"),
            "signature": ("Build not supported", "error")}.get(report.kind, ("Patch did not complete", "error"))


def restore_message(outcome: str, detail: str = "") -> Tuple[str, str]:
    """(friendly message, error kind) for a ``RestoreReport.outcome`` that was not ok."""
    d = (detail or "").strip()
    table = {
        "no_backup": ("There is no backup of the original voice module for this install, so there is nothing "
                      "to restore. Discord can repair it with Settings > Repair, or by reinstalling.", "other"),
        "bad_backup": ("The backup does not match the original module any more, so it was not used. "
                       "Reinstall Discord to get a clean voice module.", "other"),
        "stale_backup": ("The backup belongs to an older Discord version (Discord updated since). "
                         "The new module is not patched; there is nothing to restore.", "other"),
        "locked": ("Discord's voice module is in use. Close Discord completely (also from the tray icon) "
                   "and try again.", "running"),
        "discord_running": ("Discord is still running and was not closed. Close it, including the tray icon, "
                            "and try again.", "running"),
        "missing": ("The voice module was not found. Open Discord once so it downloads its voice module.",
                    "io"),
    }
    msg, kind = table.get(outcome, (d or "Could not restore the original module.", "other"))
    return msg, kind


# --------------------------------------------------------------------------
# Log buffer (thread-safe, display-free)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class LogLine:
    ts: str
    level: str      # info | ok | warn | error | step
    text: str


class LogBuffer:
    def __init__(self, maxlen: int = 2000):
        self._lines: Deque[LogLine] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._listeners: List[Callable[[LogLine], None]] = []

    def add(self, level: str, text: str) -> LogLine:
        line = LogLine(datetime.now().strftime("%H:%M:%S"), level, text)
        with self._lock:
            self._lines.append(line)
            listeners = list(self._listeners)
        for fn in listeners:
            fn(line)
        return line

    def lines(self) -> List[LogLine]:
        with self._lock:
            return list(self._lines)

    def subscribe(self, fn: Callable[[LogLine], None]) -> None:
        with self._lock:
            self._listeners.append(fn)

    def as_text(self) -> str:
        return "\n".join(f"{ln.ts}  {ln.text}" for ln in self.lines())

    def clear(self) -> None:
        with self._lock:
            self._lines.clear()
