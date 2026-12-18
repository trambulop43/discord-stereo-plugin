"""Offline license verification, machine id and token storage.

Token format::

    base64url(payload_json) + "." + base64url(ed25519_signature)

The signature covers the *exact* payload bytes that were base64url-encoded, so
nothing is re-serialised before verification. Payload (version 1)::

    {"v": 1, "id": "<random id>", "sub": "<licensee>",
     "mid": "<machine id or '*'>", "exp": <unix time or 0>, "feat": ["stereo", ...]}

Only the Ed25519 *public* key ships with the client (``_pubkey.PUBLIC_KEY_B64``).
The private key and the key generator live outside the repository.

This is an offline deterrent, not DRM: anybody who can edit the client can
bypass it. See ``dev-private/README.md`` (developer checkout only) for the
honest list of limits.
"""

from __future__ import annotations

import base64
import binascii
import getpass
import hashlib
import json
import os
import platform
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import _pubkey

TOKEN_VERSION = 1
ENV_HOME = "STEREOPATCH_HOME"
LICENSE_FILENAME = "license.key"
ALL_FEATURES = "*"          # a license whose feat list contains "*" covers every feature
BULK_MACHINE = "*"          # mid value of a bulk / site key
MAX_TOKEN_LEN = 4096        # real tokens are ~250 chars; refuse absurd input early

_APP_SALT = b"stereopatch/machine-id/v1"
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]*$")
_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class LicenseResult:
    valid: bool
    reason: str
    licensee: str | None = None
    features: tuple[str, ...] = ()
    expires: int = 0            # unix time, 0 = never expires
    token_id: str | None = None  # extra (not in CONTRACTS.md): payload "id", for support/revocation lists


# --------------------------------------------------------------------------- helpers

def _fail(reason: str, **extra: object) -> LicenseResult:
    return LicenseResult(valid=False, reason=reason, **extra)  # type: ignore[arg-type]


def _b64url_decode(text: str) -> bytes:
    """Strict base64url decode (padding optional). Raises ValueError on any problem."""
    if not _B64URL_RE.match(text) or len(text) % 4 == 1:
        raise ValueError("not base64url")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as exc:  # pragma: no cover - guarded above
        raise ValueError(str(exc)) from exc


def _normalize_machine(value: str) -> str:
    """Canonical form for comparing machine ids: uppercase, no dashes or spaces."""
    return re.sub(r"[\s-]", "", value).upper()


def _format_date(ts: int) -> str:
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return str(ts)


def format_expiry(expires: int) -> str:
    """Human readable expiry for a LicenseResult.expires value."""
    return "never expires" if not expires else f"expires {_format_date(expires)} (UTC)"


def has_feature(features: tuple[str, ...] | list[str], feature: str | None) -> bool:
    """True if ``feature`` is covered by ``features`` (None = no particular feature needed)."""
    return feature is None or ALL_FEATURES in features or feature in features


def _load_public_key() -> Ed25519PublicKey | None:
    # Read the constant at call time so tests can monkeypatch stereopatch._pubkey.
    try:
        raw = base64.b64decode(_pubkey.PUBLIC_KEY_B64, validate=True)
        if len(raw) != 32:
            return None
        return Ed25519PublicKey.from_public_bytes(raw)
    except (binascii.Error, ValueError, TypeError):
        return None


# --------------------------------------------------------------------------- machine id

def _read_machine_guid() -> str | None:
    """HKLM\\SOFTWARE\\Microsoft\\Cryptography\\MachineGuid, or None if unavailable."""
    try:
        import winreg  # type: ignore[import-not-found]  # Windows only
    except ImportError:
        return None
    try:
        # KEY_WOW64_64KEY: same value whether the interpreter is 32- or 64-bit.
        access = winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0, access) as key:
            value, _kind = winreg.QueryValueEx(key, "MachineGuid")
    except OSError:
        return None
    value = str(value).strip()
    return value or None


def _fallback_identity() -> str:
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001 - getpass can raise several things on odd hosts
        user = ""
    return f"host:{platform.node()}|user:{user}"


def machine_id() -> str:
    """Stable, non-reversible machine id, e.g. ``3F9A-01BC-77D2-E4A0-95C1``.

    SHA-256 over (MachineGuid + fixed app salt), first 20 hex chars in groups of 4.
    Falls back to hostname + username if the registry value cannot be read.
    There is deliberately no environment override: it would let a machine-bound
    key be shared by copying one environment variable.
    """
    guid = _read_machine_guid()
    identity = f"guid:{guid.lower()}" if guid else _fallback_identity()
    digest = hashlib.sha256(_APP_SALT + b"|" + identity.encode("utf-8")).hexdigest().upper()[:20]
    return "-".join(digest[i:i + 4] for i in range(0, 20, 4))


# --------------------------------------------------------------------------- verification

def verify_token(
    token: str,
    machine: str | None = None,
    now: int | None = None,
    feature: str | None = None,
) -> LicenseResult:
    """Verify ``token`` offline. Never raises on bad input; failures come back as valid=False.

    ``machine`` defaults to this machine's id, ``now`` to the current time.
    ``feature`` (extra, optional) additionally requires that feature to be licensed.
    """
    try:
        return _verify(token, machine, now, feature)
    except Exception as exc:  # noqa: BLE001 - contract: never raise out of verify_token
        return _fail(f"License check failed unexpectedly ({type(exc).__name__}).")


def _verify(token: object, machine: str | None, now: int | None, feature: str | None) -> LicenseResult:
    if not isinstance(token, str):
        return _fail("License key is malformed (not text).")
    token = _WS_RE.sub("", token)  # tolerate line wraps / stray whitespace from copy-paste
    if not token:
        return _fail("No license key provided.")
    if len(token) > MAX_TOKEN_LEN:
        return _fail("License key is malformed (too long).")

    parts = token.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return _fail("License key is malformed (expected two dot-separated parts).")
    try:
        payload_bytes = _b64url_decode(parts[0])
        signature = _b64url_decode(parts[1])
    except ValueError:
        return _fail("License key is malformed (bad base64 encoding).")
    if len(signature) != 64:
        return _fail("License key is malformed (bad signature length).")

    public_key = _load_public_key()
    if public_key is None:
        return _fail("This build has no valid license public key and cannot verify licenses.")
    try:
        public_key.verify(signature, payload_bytes)
    except InvalidSignature:
        return _fail("License signature is invalid (key was altered or not issued by the developers).")

    # Signature is good: from here on the payload is authentic, so failure results may carry its details.
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return _fail("License payload is not valid JSON.")
    if not isinstance(payload, dict):
        return _fail("License payload is malformed.")

    version = payload.get("v")
    if type(version) is not int or version != TOKEN_VERSION:
        return _fail(f"Unsupported license version {version!r}; update the app or request a new key.")

    token_id, licensee = payload.get("id"), payload.get("sub")
    mid, exp, feat = payload.get("mid"), payload.get("exp"), payload.get("feat")
    if (
        not isinstance(token_id, str) or not token_id
        or not isinstance(licensee, str) or not licensee
        or not isinstance(mid, str) or not mid
        or type(exp) is not int or exp < 0
        or not isinstance(feat, list) or not all(isinstance(f, str) for f in feat)
    ):
        return _fail("License payload is malformed (missing or invalid fields).")

    features = tuple(feat)
    info = {"licensee": licensee, "features": features, "expires": exp, "token_id": token_id}

    this_machine = machine if machine is not None else machine_id()
    if mid != BULK_MACHINE and _normalize_machine(mid) != _normalize_machine(this_machine):
        return _fail("This license was issued for a different machine.", **info)

    current = int(time.time()) if now is None else now
    if exp != 0 and current >= exp:
        return _fail(f"License expired on {_format_date(exp)} (UTC).", **info)

    if not has_feature(features, feature):
        return _fail(f"License does not include the '{feature}' feature.", **info)

    scope = "any machine" if mid == BULK_MACHINE else "this machine"
    return LicenseResult(
        valid=True,
        reason=f"Licensed to {licensee} for {scope}; {format_expiry(exp)}.",
        **info,
    )


# --------------------------------------------------------------------------- token storage

def license_dir() -> Path:
    """%APPDATA%\\StereoPatch, or $STEREOPATCH_HOME when set (used by tests)."""
    override = os.environ.get(ENV_HOME)
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / "StereoPatch"


def license_path() -> Path:
    return license_dir() / LICENSE_FILENAME


def load_token() -> str | None:
    """Return the stored token, or None if there is none (or it cannot be read)."""
    try:
        text = license_path().read_text(encoding="utf-8-sig")  # -sig: tolerate Notepad/PowerShell BOM
    except (OSError, UnicodeDecodeError):
        return None
    text = _WS_RE.sub("", text)
    return text or None


def save_token(token: str) -> None:
    """Store the token at license_path() (atomic replace). Does not verify it; callers should."""
    cleaned = _WS_RE.sub("", token or "")
    if not cleaned:
        raise ValueError("Refusing to save an empty license key.")
    path = license_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(cleaned + "\n", encoding="utf-8")
    os.replace(tmp, path)


def remove_token() -> bool:
    """Delete the stored token. Returns True if one existed."""
    try:
        license_path().unlink()
    except FileNotFoundError:
        return False
    return True


def current_license() -> LicenseResult:
    """Load the stored token and verify it for this machine."""
    token = load_token()
    if token is None:
        return _fail(
            "No license installed. Run 'stereopatch license machine-id' and send the id to the "
            "developers to get a key, then 'stereopatch license install <key>'."
        )
    return verify_token(token, machine_id())
