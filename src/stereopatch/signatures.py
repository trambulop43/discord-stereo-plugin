"""Byte signatures: loading, validation and wildcard matching.

A signature is a JSON file in ``src/stereopatch/signatures/``. ``pattern`` and ``patch``
are space-separated hex bytes; ``??`` is a wildcard (in ``patch`` it means "keep the
original byte"). See docs/CONTRACTS.md.
"""
from __future__ import annotations

import json
import mmap
import re
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Union

FEATURES: tuple[str, ...] = ("stereo", "highpass", "bitrate", "gain")
STATUSES: tuple[str, ...] = ("unverified", "verified")

Token = Optional[int]  # None == wildcard
Buffer = Union[bytes, bytearray, mmap.mmap]


class SignatureError(ValueError):
    """A signature file is malformed, or a pattern cannot be used."""


# ---------------------------------------------------------------------------
# hex pattern helpers
# ---------------------------------------------------------------------------
def parse_hex_pattern(text: str, what: str = "pattern") -> list[Token]:
    """Parse ``"48 8B ?? E8"`` into ``[0x48, 0x8B, None, 0xE8]``."""
    if not isinstance(text, str):
        raise SignatureError(f"{what} must be a string, got {type(text).__name__}")
    tokens = text.split()
    if not tokens:
        raise SignatureError(f"{what} is empty")
    out: list[Token] = []
    for tok in tokens:
        if tok == "??":
            out.append(None)
        elif len(tok) == 2 and all(c in string.hexdigits for c in tok):
            out.append(int(tok, 16))
        else:
            raise SignatureError(f"bad {what} token {tok!r} (want two hex digits or ??)")
    return out


def format_hex_pattern(tokens: list[Token]) -> str:
    return " ".join("??" if t is None else f"{t:02X}" for t in tokens)


# ---------------------------------------------------------------------------
# Signature
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Signature:
    id: str
    feature: str
    pattern: str
    patch: str
    description: str = ""
    builds: tuple[str, ...] = ()
    module_sha256: tuple[str, ...] = ()
    status: str = "unverified"
    expect_matches: int = 1
    notes: str = ""
    # False = opt-in: applied only when its feature is selected explicitly or via --only,
    # never by a plain `patch` with no feature filter.
    default: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id.strip():
            raise SignatureError("signature needs a non-empty string 'id'")
        sid = self.id
        if not isinstance(self.default, bool):
            raise SignatureError(f"{sid}: default must be true or false")
        if self.feature not in FEATURES:
            raise SignatureError(f"{sid}: feature {self.feature!r} not in {list(FEATURES)}")
        if self.status not in STATUSES:
            raise SignatureError(f"{sid}: status {self.status!r} not in {list(STATUSES)}")
        if isinstance(self.expect_matches, bool) or not isinstance(self.expect_matches, int) \
                or self.expect_matches < 1:
            raise SignatureError(f"{sid}: expect_matches must be an integer >= 1")
        pat = parse_hex_pattern(self.pattern, f"{sid}: pattern")
        pch = parse_hex_pattern(self.patch, f"{sid}: patch")
        if len(pat) != len(pch):
            raise SignatureError(
                f"{sid}: pattern has {len(pat)} tokens but patch has {len(pch)}")
        if all(t is None for t in pat):
            raise SignatureError(f"{sid}: pattern has no literal bytes")
        if all(t is None for t in pch):
            raise SignatureError(f"{sid}: patch changes nothing (all ??)")
        if format_hex_pattern(_overlay(pat, pch)) == format_hex_pattern(pat):
            raise SignatureError(f"{sid}: patch is a no-op for this pattern")
        for name in ("builds", "module_sha256"):
            val = getattr(self, name)
            if not isinstance(val, tuple) or not all(isinstance(v, str) for v in val):
                raise SignatureError(f"{sid}: {name} must be a list of strings")

    # -- parsed views -----------------------------------------------------
    @property
    def pattern_tokens(self) -> list[Token]:
        return parse_hex_pattern(self.pattern)

    @property
    def patch_tokens(self) -> list[Token]:
        return parse_hex_pattern(self.patch)

    @property
    def length(self) -> int:
        return len(self.pattern_tokens)

    @property
    def patched_pattern(self) -> str:
        """The pattern as it reads *after* the patch has been written."""
        return format_hex_pattern(_overlay(self.pattern_tokens, self.patch_tokens))

    @classmethod
    def from_dict(cls, data: dict[str, Any], source: str = "") -> "Signature":
        where = f"{source}: " if source else ""
        if not isinstance(data, dict):
            raise SignatureError(f"{where}signature must be a JSON object")
        missing = [k for k in ("id", "feature", "pattern", "patch") if k not in data]
        if missing:
            raise SignatureError(f"{where}missing field(s): {', '.join(missing)}")

        def as_tuple(key: str) -> tuple[str, ...]:
            val = data.get(key, [])
            if isinstance(val, str):
                val = [val]
            if not isinstance(val, (list, tuple)):
                raise SignatureError(f"{where}{key} must be a list of strings")
            return tuple(val)

        try:
            return cls(
                id=data["id"],
                feature=data["feature"],
                pattern=data["pattern"],
                patch=data["patch"],
                description=str(data.get("description", "")),
                builds=as_tuple("builds"),
                module_sha256=as_tuple("module_sha256"),
                status=data.get("status", "unverified"),
                expect_matches=data.get("expect_matches", 1),
                notes=str(data.get("notes", "")),
                default=data.get("default", True),
            )
        except SignatureError as exc:
            raise SignatureError(f"{where}{exc}") from None


def _overlay(pattern: list[Token], patch: list[Token]) -> list[Token]:
    return [p if p is not None else q for q, p in zip(pattern, patch)]


# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------
def default_signature_dir() -> Path:
    return Path(__file__).resolve().parent / "signatures"


def load_signatures(dir: Path | None = None) -> list[Signature]:  # noqa: A002 (contract name)
    """Load and validate every ``*.json`` in ``dir`` (default: the packaged directory).

    Raises :class:`SignatureError` naming the offending file on any problem, including
    duplicate ids. A missing directory yields an empty list.
    """
    directory = Path(dir) if dir is not None else default_signature_dir()
    if not directory.is_dir():
        return []
    sigs: list[Signature] = []
    seen: dict[str, str] = {}
    for path in sorted(directory.glob("*.json")):
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise SignatureError(f"{path.name}: cannot read JSON: {exc}") from None
        entries = raw if isinstance(raw, list) else [raw]
        for entry in entries:
            sig = Signature.from_dict(entry, source=path.name)
            if sig.id in seen:
                raise SignatureError(
                    f"{path.name}: duplicate signature id {sig.id!r} (also in {seen[sig.id]})")
            seen[sig.id] = path.name
            sigs.append(sig)
    return sigs


# ---------------------------------------------------------------------------
# matching
# ---------------------------------------------------------------------------
def find_matches(data: Buffer, pattern: str) -> list[int]:
    """Return every offset (ascending, overlaps included) where ``pattern`` matches ``data``.

    Strategy: pick the longest run of literal bytes in the pattern, locate it with
    ``find`` (memchr-speed on bytes and mmap), and confirm the full wildcard pattern with
    a precompiled regex anchored at the implied start. Patterns whose longest literal
    run is very common in the file (e.g. a lone 00 or CC) degrade towards a linear scan
    of candidates; recon should anchor on rarer bytes.
    """
    if isinstance(data, memoryview):
        data = data.tobytes()
    tokens = parse_hex_pattern(pattern)
    n = len(tokens)

    best_start, best_len = 0, 0
    run_start = None
    for i, tok in enumerate(tokens + [None]):  # sentinel closes the last run
        if tok is not None:
            if run_start is None:
                run_start = i
        elif run_start is not None:
            if i - run_start > best_len:
                best_start, best_len = run_start, i - run_start
            run_start = None
    if best_len == 0:
        raise SignatureError("pattern has no literal bytes")

    anchor = bytes(tokens[best_start:best_start + best_len])  # type: ignore[arg-type]
    rx = re.compile(
        b"".join(b"." if t is None else re.escape(bytes([t])) for t in tokens), re.DOTALL)

    size = len(data)
    found: list[int] = []
    pos = 0
    while True:
        hit = data.find(anchor, pos)
        if hit < 0:
            break
        start = hit - best_start
        if start >= 0 and start + n <= size and rx.match(data, start):
            found.append(start)
        pos = hit + 1
    return found
