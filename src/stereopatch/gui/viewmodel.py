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
from pathlib import PurePath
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
    raw: Dict[str, Any] = field(default_factory=dict, compare=False, hash=False)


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

FEATURES: Tuple[Tuple[str, str, str, str], ...] = (
    ("stereo", "Stereo",
     "Send true two-channel audio instead of a mono downmix.",
     "Makes Discord's voice encoder keep both channels. Needed for left/right separation."),
    ("highpass", "Remove high-pass filter",
     "Keep bass and low voice frequencies below 100 Hz.",
     "Disables the filter that cuts everything below roughly 100 Hz from your microphone."),
    ("bitrate", "Raise bitrate cap",
     "Let the encoder go past Discord's default bitrate ceiling.",
     "Lifts the encoder's maximum bitrate so music and instruments keep their detail."),
    ("gain", "Disable gain control",
     "Stop automatic level adjustment so loudness stays natural.",
     "Turns off automatic gain control so quiet passages are not pumped up and loud ones squashed."),
)
FEATURE_KEYS = tuple(f[0] for f in FEATURES)


def build_features(signature_status: Dict[str, str]) -> List[FeatureInfo]:
    """FeatureInfo list in display order; unknown features default to 'missing'."""
    return [
        FeatureInfo(key, label, desc, tip, signature_status.get(key, "missing"))
        for key, label, desc, tip in FEATURES
    ]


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
    return InstallStatus(
        patched=bool(_first(raw, "patched", "is_patched")),
        backup_present=bool(_first(raw, "backup_present", "backup", "has_backup", "backup_exists")),
        user_disabled=bool(_first(raw, "user_disabled", "disabled")),
        update_needed=bool(_first(raw, "update_needed", "needs_update", "stale")),
        raw=raw,
    )


def install_state(status: InstallStatus, licensed: bool) -> InstallState:
    """What the card pill says and where the master switch sits."""
    if status.patched and not status.user_disabled:
        return InstallState("active", Pill("Active", "ok"), True)
    if status.user_disabled:
        return InstallState("off", Pill("Off \u00b7 original restored", "muted"), False)
    if status.update_needed:
        return InstallState("update", Pill("Update needed", "warn"), False)
    if not licensed:
        return InstallState("locked", Pill("Locked", "accent"), False)
    return InstallState("unpatched", Pill("Not patched", "neutral"), False)


def patch_controls(state: InstallState, licensed: bool, busy: bool, has_install: bool) -> Controls:
    """Which controls are live. Restore / turning OFF never need a licence."""
    can_patch = has_install and licensed and not busy
    if state.code == "active":
        label = "Re-apply patch"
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
    ok = bad == 0 and bool(lines)
    if not lines:
        summary = "Nothing to do"
    elif bad:
        summary = f"{bad} signature(s) did not match; nothing unsafe was written"
    elif dry_run:
        summary = f"Dry run: {applied} change(s) would be applied, {already} already in place"
    else:
        summary = f"{applied} change(s) applied, {already} already in place"
    backup = getattr(report, "backup", None)
    return ReportInfo(
        ok=ok,
        dry_run=dry_run or bool(getattr(report, "dry_run", False)),
        summary=summary,
        results=lines,
        sha_before=str(getattr(report, "sha_before", "") or ""),
        sha_after=str(getattr(report, "sha_after", "") or ""),
        backup=str(backup) if backup else "",
    )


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
