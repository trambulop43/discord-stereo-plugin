"""License gate: call ``require_license()`` before anything that modifies Discord.

``scan``, ``status``, ``restore`` and ``license`` must never be gated, so users can
always inspect and undo.
"""

from __future__ import annotations

from . import license as _license
from .license import LicenseResult


class LicenseError(Exception):
    """Raised when no valid license covers the requested operation."""

    def __init__(self, reason: str, result: LicenseResult | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.result = result


def require_license(feature: str | None = None) -> LicenseResult:
    """Return the current valid LicenseResult, or raise LicenseError(reason).

    With ``feature`` given (e.g. ``"stereo"``) the license must also cover it.
    """
    result = _license.current_license()
    if not result.valid:
        raise LicenseError(result.reason, result)
    if not _license.has_feature(result.features, feature):
        raise LicenseError(f"License does not include the '{feature}' feature.", result)
    return result
