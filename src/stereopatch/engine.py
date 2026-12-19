"""Patch engine: plan / apply / restore / status for ``discord_voice.node``.

Safety rules (see docs/CONTRACTS.md):

* every signature must match exactly ``expect_matches`` times or nothing is written for it;
* any *ambiguous* signature aborts the whole apply;
* a backup (``discord_voice.node.stereopatch.bak``) and a manifest (``stereopatch.json``)
  with SHA-256 hashes are written before the first write to the module;
* the module is replaced atomically (temp file + ``os.replace``);
* patching an already patched module is a no-op that reports ``already``;
* ``dry_run`` never writes anything;
* a locked module (Discord running) yields ``outcome == "locked"``, not a traceback.

``index.js`` (the voice module's JS shim) gets a second, independent patch (``jspatches.py``):
one reversible hook with its own backup (``index.js.stereopatch.bak``) and manifest
(``stereopatch.js.json``). It follows the same rules: exact-anchor match, backup before the
first write, atomic replace, verified hash, restore from the verified backup.

Besides the manifest, a small per-install state file (``stereopatch.state.json`` in the
Discord root, which survives module updates) remembers the *user_disabled* choice and the
last patched module so a Discord update can be told apart from "never patched".
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from . import __version__, jspatches
from .discovery import Install
from .signatures import FEATURES, Signature, find_matches

BACKUP_SUFFIX = ".stereopatch.bak"
TMP_SUFFIX = ".stereopatch.tmp"
MANIFEST_NAME = "stereopatch.json"
STATE_NAME = "stereopatch.state.json"
JS_MANIFEST_NAME = "stereopatch.js.json"
MANIFEST_SCHEMA = 1

# PatchReport.outcome values
OUTCOME_APPLIED = "applied"
OUTCOME_ALREADY = "already"
OUTCOME_PARTIAL = "partial"                # some signatures written, some had no match
OUTCOME_SIGNATURE_PROBLEM = "signature_problem"  # nothing written: no match / ambiguous
OUTCOME_NO_SIGNATURES = "no_signatures"    # nothing selected
OUTCOME_LOCKED = "locked"                  # module in use / not writable
OUTCOME_DISCORD_RUNNING = "discord_running"  # set by app.py when consent to close was missing
OUTCOME_ERROR = "error"

_CHUNK = 1 << 20


# ---------------------------------------------------------------------------
# result types
# ---------------------------------------------------------------------------
@dataclass
class SigResult:
    sig_id: str
    status: str  # "applied" | "already" | "no_match" | "ambiguous" | "skipped"
    offsets: list[int] = field(default_factory=list)
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.sig_id, "status": self.status,
                "offsets": list(self.offsets), "detail": self.detail}


@dataclass
class PatchReport:
    install: Install
    sha_before: str
    sha_after: str | None
    results: list[SigResult]
    dry_run: bool
    backup: Path | None
    outcome: str = ""
    error: str | None = None
    wrote: bool = False
    sha_predicted: str | None = None  # hash the module would have after the patch

    @property
    def ok(self) -> bool:
        return self.outcome in (OUTCOME_APPLIED, OUTCOME_ALREADY)

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel": self.install.channel,
            "app_version": self.install.app_version,
            "voice_node": str(self.install.voice_node),
            "outcome": self.outcome,
            "ok": self.ok,
            "error": self.error,
            "dry_run": self.dry_run,
            "wrote": self.wrote,
            "sha_before": self.sha_before,
            "sha_after": self.sha_after,
            "sha_predicted": self.sha_predicted,
            "backup": str(self.backup) if self.backup else None,
            "results": [r.to_dict() for r in self.results],
        }


@dataclass
class RestoreReport:
    install: Install
    ok: bool
    outcome: str  # restored | no_backup | bad_backup | stale_backup | locked | missing | error
    detail: str = ""
    wrote: bool = False
    sha_before: str | None = None
    sha_after: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel": self.install.channel,
            "app_version": self.install.app_version,
            "voice_node": str(self.install.voice_node),
            "ok": self.ok,
            "outcome": self.outcome,
            "detail": self.detail,
            "wrote": self.wrote,
            "sha_before": self.sha_before,
            "sha_after": self.sha_after,
        }


# ---------------------------------------------------------------------------
# hashing / paths / small io helpers
# ---------------------------------------------------------------------------
def sha256_bytes(data: bytes | bytearray) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(_CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().upper()


def _norm(h: Any) -> str:
    return h.upper() if isinstance(h, str) else ""


def backup_path(install: Install) -> Path:
    return install.voice_node.with_name(install.voice_node.name + BACKUP_SUFFIX)


def manifest_path(install: Install) -> Path:
    return install.module_dir / MANIFEST_NAME


def state_path(install: Install) -> Path:
    return install.root / STATE_NAME


def js_path(install: Install) -> Path:
    return install.module_dir / jspatches.JS_NAME


def js_backup_path(install: Install) -> Path:
    return install.module_dir / (jspatches.JS_NAME + BACKUP_SUFFIX)


def js_manifest_path(install: Install) -> Path:
    return install.module_dir / JS_MANIFEST_NAME


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _is_locked(exc: BaseException) -> bool:
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None


def _atomic_write(path: Path, data: bytes) -> None:
    """Write ``data`` to ``path`` via a temp file in the same directory + ``os.replace``."""
    tmp = path.with_name(path.name + TMP_SUFFIX)
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _write_json(path: Path, obj: dict[str, Any]) -> None:
    _atomic_write(path, (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def _check_writable(path: Path) -> None:
    """Raise PermissionError if the module is held open (Discord running)."""
    with open(path, "r+b"):
        pass


# ---------------------------------------------------------------------------
# manifest + state
# ---------------------------------------------------------------------------
def read_manifest(install: Install) -> dict[str, Any] | None:
    return _read_json(manifest_path(install))


def read_state(install: Install) -> dict[str, Any]:
    return _read_json(state_path(install)) or {}


def _write_state(install: Install, state: dict[str, Any]) -> bool:
    try:
        if not install.root.is_dir():
            return False
        _write_json(state_path(install), state)
        return True
    except OSError:
        return False


def is_user_disabled(install: Install) -> bool:
    """True when the user turned the patch off (manifest flag or sticky root state)."""
    manifest = read_manifest(install)
    if manifest and manifest.get("user_disabled") is True:
        return True
    return read_state(install).get("user_disabled") is True


def set_user_disabled(install: Install, value: bool) -> bool:
    """Persist the user's on/off choice. Returns True if stored somewhere.

    Stored in the manifest (next to the backup) and in ``stereopatch.state.json`` in the
    Discord root, which survives the module directory being replaced by an update.
    Setting it to True with no manifest creates a minimal one.
    """
    stored = False
    manifest = read_manifest(install)
    if manifest is not None or value:
        manifest = manifest or {"schema": MANIFEST_SCHEMA}
        manifest["user_disabled"] = bool(value)
        manifest["user_disabled_at"] = _now()
        try:
            _write_json(manifest_path(install), manifest)
            stored = True
        except OSError:
            pass
    state = read_state(install)
    state["user_disabled"] = bool(value)
    if value:
        state.pop("last_patched", None)
    if _write_state(install, state):
        stored = True
    return stored


# ---------------------------------------------------------------------------
# evaluation (pure, in-memory)
# ---------------------------------------------------------------------------
@dataclass
class _Eval:
    sig: Signature
    result: SigResult
    unpatched: list[int] = field(default_factory=list)  # offsets still to write
    patched: list[int] = field(default_factory=list)    # offsets already in patched state


def normalize_features(features: Iterable[str] | None) -> set[str] | None:
    if features is None:
        return None
    feats = {f.strip().lower() for f in features if f and f.strip()}
    bad = feats - set(FEATURES)
    if bad:
        raise ValueError(f"unknown feature(s): {', '.join(sorted(bad))}; known: {', '.join(FEATURES)}")
    return feats or None


def _hex(offsets: list[int]) -> str:
    return ", ".join(f"0x{o:X}" for o in offsets[:6]) + (" ..." if len(offsets) > 6 else "")


def _evaluate_one(data: bytes, sig: Signature) -> _Eval:
    orig = set(find_matches(data, sig.pattern))
    patched = set(find_matches(data, sig.patched_pattern))
    unpatched = sorted(orig - patched)
    done = sorted(patched)
    everything = sorted(orig | patched)
    tag = f" [{sig.status}]"
    if not everything:
        res = SigResult(sig.id, "no_match", [], "pattern not found in this build")
    elif len(everything) != sig.expect_matches:
        res = SigResult(sig.id, "ambiguous", everything,
                        f"{len(everything)} matches, expected {sig.expect_matches}: {_hex(everything)}")
    elif not unpatched:
        res = SigResult(sig.id, "already", done, f"already patched at {_hex(done)}")
    elif not done:
        res = SigResult(sig.id, "applied", unpatched, f"matched at {_hex(unpatched)}{tag}")
    else:
        res = SigResult(sig.id, "ambiguous", everything,
                        f"partially patched ({len(done)} of {len(everything)} locations); "
                        "restore the original module first")
    return _Eval(sig, res, unpatched if res.status == "applied" else [], done)


def _write_positions(sig: Signature, offsets: list[int]) -> set[int]:
    idx = [i for i, t in enumerate(sig.patch_tokens) if t is not None]
    return {off + i for off in offsets for i in idx}


def _flag_overlaps(evals: list[_Eval]) -> None:
    """Two signatures that write the same bytes cannot both be trusted: mark ambiguous."""
    owner: dict[int, _Eval] = {}
    for ev in evals:
        if ev.result.status not in ("applied", "already"):
            continue
        offsets = ev.unpatched if ev.result.status == "applied" else ev.patched
        for pos in _write_positions(ev.sig, offsets):
            other = owner.get(pos)
            if other is None:
                owner[pos] = ev
                continue
            for bad, partner in ((ev, other), (other, ev)):
                if bad.result.status == "applied":
                    bad.result = SigResult(bad.sig.id, "ambiguous", bad.result.offsets,
                                           f"writes overlap with signature {partner.sig.id!r}")
                    bad.unpatched = []


def normalize_only(only: Iterable[str] | str | None, sigs: Iterable[Signature]) -> set[str] | None:
    """Validate a list of signature ids (``--only``). ``None``/empty means no restriction."""
    if only is None:
        return None
    if isinstance(only, str):
        only = only.split(",")
    ids = {i.strip() for i in only if i and i.strip()}
    if not ids:
        return None
    known = {s.id for s in sigs}
    bad = ids - known
    if bad:
        raise ValueError(f"unknown signature id(s): {', '.join(sorted(bad))}; "
                         f"known: {', '.join(sorted(known))}")
    return ids


def skip_reason(sig: Signature, feats: set[str] | None, only: set[str] | None) -> str | None:
    """Why ``sig`` is not part of this run, or None if it is selected.

    Precedence: ``only`` (exact ids) > ``feats`` (every signature of those features) >
    default set (signatures not marked ``default: false``)."""
    if only is not None:
        return None if sig.id in only else "not in the --only selection"
    if feats is not None:
        return None if sig.feature in feats else f"feature {sig.feature!r} not selected"
    return None if sig.default else \
        "optional signature: select its feature explicitly or use --only to include it"


def select_signatures(sigs: Iterable[Signature], feats: set[str] | None = None,
                      only: set[str] | None = None) -> list[Signature]:
    return [s for s in sigs if skip_reason(s, feats, only) is None]


def _evaluate(data: bytes, sigs: Iterable[Signature], feats: set[str] | None,
              only: set[str] | None = None) -> list[_Eval]:
    evals: list[_Eval] = []
    for sig in sigs:
        reason = skip_reason(sig, feats, only)
        if reason is not None:
            evals.append(_Eval(sig, SigResult(sig.id, "skipped", [], reason)))
        else:
            evals.append(_evaluate_one(data, sig))
    _flag_overlaps(evals)
    return evals


@dataclass
class _JsEval:
    """Result of looking at ``index.js`` for a set of JS patches (see jspatches.py)."""
    results: list[SigResult] = field(default_factory=list)
    raw: bytes | None = None             # index.js as read (only when it could be planned)
    base: bytes = b""                    # the same text with any hook of ours removed
    new_text: str | None = None          # what to write, None when nothing changes
    applied: list[str] = field(default_factory=list)   # ids that will be written


def _evaluate_js(install: Install, js_patches: Iterable[Any] | None, feats: set[str] | None,
                 only: set[str] | None) -> _JsEval:
    """Pure with respect to the disk except for one read of index.js. Never writes."""
    patches = list(js_patches or [])
    out = _JsEval()
    if not patches:
        return out
    wanted: list[str] = []
    skipped: dict[str, SigResult] = {}
    for p in patches:
        reason = skip_reason(p, feats, only)
        if reason is None:
            wanted.append(p.id)
        else:
            skipped[p.id] = SigResult(p.id, "skipped", [], reason)
    decided: dict[str, tuple[str, str]] = {}
    if wanted:
        target = js_path(install)
        try:
            raw = target.read_bytes()
            text = raw.decode("utf-8")
        except FileNotFoundError:
            decided = {i: ("no_match", f"{target.name} not found next to the voice module") for i in wanted}
        except (OSError, UnicodeDecodeError) as exc:
            decided = {i: ("no_match", f"cannot read {target.name}: {exc}") for i in wanted}
        else:
            decided, out.new_text = jspatches.plan(text, wanted, jspatches.trace_dir())
            out.raw = raw
            state = jspatches.inspect(text)
            out.base = state.base.encode("utf-8") if state.problem is None else b""
            out.applied = [i for i, (status, _d) in decided.items() if status == "applied"]
    for p in patches:
        out.results.append(skipped[p.id] if p.id in skipped
                           else SigResult(p.id, decided[p.id][0], [], decided[p.id][1]))
    return out


def _outcome(results: list[SigResult]) -> str:
    active = [r for r in results if r.status != "skipped"]
    if not active:
        return OUTCOME_NO_SIGNATURES
    statuses = {r.status for r in active}
    if "ambiguous" in statuses:
        return OUTCOME_SIGNATURE_PROBLEM
    if "no_match" in statuses:
        return OUTCOME_PARTIAL if "applied" in statuses else OUTCOME_SIGNATURE_PROBLEM
    if "applied" in statuses:
        return OUTCOME_APPLIED
    return OUTCOME_ALREADY


def _build_patched(data: bytes, evals: list[_Eval]) -> bytes:
    buf = bytearray(data)
    for ev in evals:
        if ev.result.status != "applied":
            continue
        tokens = ev.sig.patch_tokens
        for off in ev.unpatched:
            for i, tok in enumerate(tokens):
                if tok is not None:
                    buf[off + i] = tok
    return bytes(buf)


def _new_report(install: Install, dry_run: bool) -> PatchReport:
    return PatchReport(install=install, sha_before="", sha_after=None, results=[],
                       dry_run=dry_run, backup=None)


def blocked_report(install: Install, outcome: str, error: str, dry_run: bool = False) -> PatchReport:
    """A report for a patch that was not attempted (used by app.py)."""
    rep = _new_report(install, dry_run)
    try:
        rep.sha_before = sha256_file(install.voice_node)
    except OSError:
        pass
    rep.outcome, rep.error = outcome, error
    return rep


def _read_module(install: Install, report: PatchReport) -> bytes | None:
    try:
        return install.voice_node.read_bytes()
    except FileNotFoundError:
        report.outcome, report.error = OUTCOME_ERROR, f"voice module not found: {install.voice_node}"
    except OSError as exc:
        report.outcome = OUTCOME_LOCKED if _is_locked(exc) else OUTCOME_ERROR
        report.error = f"cannot read {install.voice_node}: {exc}"
    return None


# ---------------------------------------------------------------------------
# plan / apply
# ---------------------------------------------------------------------------
def plan(install: Install, sigs: Iterable[Signature], features: set[str] | None = None,
         *, only: Iterable[str] | str | None = None,
         js_patches: Iterable[Any] | None = None) -> PatchReport:
    """Read-only: what ``apply`` would do. Never writes."""
    return _run(install, sigs, features, dry_run=True, only=only, js_patches=js_patches)


def apply(install: Install, sigs: Iterable[Signature], features: set[str] | None = None,
          dry_run: bool = False, *, only: Iterable[str] | str | None = None,
          js_patches: Iterable[Any] | None = None) -> PatchReport:
    """Patch the voice module (backup first). ``dry_run`` behaves like :func:`plan`.
    ``only`` restricts the run to exact signature ids (useful to bisect a bad patch).
    ``js_patches`` (see ``jspatches.JS_PATCHES``) adds the index.js hook to the same run;
    the default ``None`` leaves index.js alone."""
    return _run(install, sigs, features, dry_run=dry_run, only=only, js_patches=js_patches)


def _write_native(install: Install, report: PatchReport, data: bytes, patched: bytes,
                  evals: list[_Eval], to_write: list[_Eval]) -> PatchReport | None:
    """Backup + atomic replace + verify for discord_voice.node.
    Returns a finished (failed) report, or None on success."""
    node = install.voice_node
    try:
        _check_writable(node)
    except OSError as exc:
        return _fail(report, exc, "module is not writable")
    try:
        report.backup = _ensure_backup(install, data, report.sha_before, report.sha_predicted,
                                       evals, to_write)
    except OSError as exc:
        return _fail(report, exc, "could not create backup/manifest (nothing was patched)")
    try:
        _atomic_write(node, patched)
    except OSError as exc:
        return _fail(report, exc, "could not replace module")
    try:
        after = sha256_file(node)
    except OSError as exc:
        return _fail(report, exc, "could not verify patched module")
    if after != report.sha_predicted:
        try:  # best effort rollback
            _atomic_write(node, data)
        except OSError:
            pass
        report.outcome, report.error = OUTCOME_ERROR, "verification failed after write; rolled back"
        return report
    report.sha_after, report.wrote = after, True
    return None


def _run(install: Install, sigs: Iterable[Signature], features: Iterable[str] | None,
         dry_run: bool, only: Iterable[str] | str | None = None,
         js_patches: Iterable[Any] | None = None) -> PatchReport:
    report = _new_report(install, dry_run)
    feats = normalize_features(features)
    sigs = list(sigs)
    js_list = list(js_patches or [])
    only_ids = normalize_only(only, [*sigs, *js_list])
    data = _read_module(install, report)
    if data is None:
        return report
    report.sha_before = sha256_bytes(data)
    evals = _evaluate(data, sigs, feats, only_ids)
    jev = _evaluate_js(install, js_list, feats, only_ids)
    native_active = [e.result.status for e in evals if e.result.status != "skipped"]
    if jev.applied and native_active and not any(st in ("applied", "already") for st in native_active):
        # The module itself cannot be patched (a Discord update moved everything): do not
        # write the index.js hook on its own and report a half-patched install.
        for res in jev.results:
            if res.status == "applied":
                res.status, res.detail = "skipped", "not applied: no native signature matched this build"
        jev.applied, jev.new_text = [], None
    report.results = [e.result for e in evals] + jev.results
    report.outcome = _outcome(report.results)

    to_write = [e for e in evals if e.result.status == "applied"]
    if (not to_write and not jev.applied) or report.outcome == OUTCOME_SIGNATURE_PROBLEM:
        # nothing to do, or an ambiguous signature aborts everything
        return report

    patched = _build_patched(data, evals) if to_write else data
    report.sha_predicted = sha256_bytes(patched)
    if dry_run:
        return report

    # --- from here on we write -------------------------------------------------
    if to_write:
        failed = _write_native(install, report, data, patched, evals, to_write)
        if failed is not None:
            return failed
    else:
        report.sha_after = report.sha_before     # node untouched (index.js-only run)
    if jev.applied:
        try:
            _write_js(install, jev)
        except OSError as exc:
            what = "could not update index.js"
            if to_write:
                what += " (the native module WAS patched)"
            return _fail(report, exc, what)
        report.wrote = True
    _record_last_patched(install, report.sha_after or report.sha_before)
    return report


def _fail(report: PatchReport, exc: OSError, what: str) -> PatchReport:
    if _is_locked(exc):
        report.outcome = OUTCOME_LOCKED
        report.error = (f"{what}: file is in use or access was denied ({exc}). "
                        "Close Discord completely (including the system tray) and try again.")
    else:
        report.outcome = OUTCOME_ERROR
        report.error = f"{what}: {exc}"
    return report


def _ensure_backup(install: Install, data: bytes, sha_before: str, sha_predicted: str,
                   evals: list[_Eval], applied: list[_Eval]) -> Path:
    """Make sure a trustworthy backup + manifest exist *before* the first write."""
    bak = backup_path(install)
    old = read_manifest(install) or {}
    orig = _norm(old.get("sha256_original"))
    history = {_norm(h) for h in old.get("sha256_patched_history", []) if isinstance(h, str)}
    history.add(_norm(old.get("sha256_patched")))
    history.discard("")

    backup_ok = False
    if orig and bak.is_file():
        try:
            backup_ok = sha256_file(bak) == orig
        except OSError:
            backup_ok = False
    still_ours = sha_before == orig or sha_before in history

    if backup_ok and still_ours:
        manifest = old
    else:
        # First patch, or Discord replaced the module since: the live file is the new baseline.
        _atomic_write(bak, data)
        if sha256_file(bak) != sha_before:
            raise OSError("backup verification failed")
        manifest = {
            "schema": MANIFEST_SCHEMA,
            "created": _now(),
            "file": install.voice_node.name,
            "backup": bak.name,
            "sha256_original": sha_before,
            "size_original": len(data),
            "pristine": not any(e.result.status == "already" for e in evals),
            "user_disabled": bool(old.get("user_disabled", False)),
            "signatures": [],
        }
        history = set()

    history.add(sha_predicted)
    manifest.update({
        "tool_version": __version__,
        "channel": install.channel,
        "app_version": install.app_version,
        "sha256_patched": sha_predicted,
        "sha256_patched_history": sorted(history),
        "updated": _now(),
    })
    merged = {s["id"]: s for s in manifest.get("signatures", []) if isinstance(s, dict) and "id" in s}
    for ev in applied:
        merged[ev.sig.id] = {"id": ev.sig.id, "feature": ev.sig.feature,
                             "status": ev.sig.status, "offsets": ev.result.offsets}
    manifest["signatures"] = list(merged.values())
    _write_json(manifest_path(install), manifest)
    return bak


def _record_last_patched(install: Install, sha_patched: str) -> None:
    state = read_state(install)
    state["last_patched"] = {"app_version": install.app_version,
                             "module_dir": str(install.module_dir),
                             "sha256_patched": sha_patched, "time": _now()}
    _write_state(install, state)


def _write_js(install: Install, jev: _JsEval) -> None:
    """Backup + atomic replace + verify for index.js. Raises OSError on any failure."""
    assert jev.raw is not None and jev.new_text is not None
    target = js_path(install)
    _check_writable(target)
    new_bytes = jev.new_text.encode("utf-8")
    predicted = sha256_bytes(new_bytes)
    modules = sorted(jspatches.module_ids(jev.new_text))
    _ensure_js_backup(install, jev.base, predicted, modules)
    _atomic_write(target, new_bytes)
    if sha256_file(target) != predicted:
        try:  # best effort rollback
            _atomic_write(target, jev.raw)
        except OSError:
            pass
        raise OSError("index.js verification failed after write; rolled back")


def _ensure_js_backup(install: Install, original: bytes, sha_patched: str,
                      modules: list[str]) -> None:
    """Make sure a verified copy of the *unhooked* index.js and its manifest exist.

    ``original`` is the current text with any hook of ours removed, so a missing manifest
    never makes a hooked file the baseline. An existing backup is reused only when it still
    verifies and is the original of this very file."""
    bak = js_backup_path(install)
    old = _read_json(js_manifest_path(install)) or {}
    sha_original = sha256_bytes(original)
    orig = _norm(old.get("sha256_original"))
    reuse = False
    if orig and orig == sha_original and bak.is_file():
        try:
            reuse = sha256_file(bak) == orig
        except OSError:
            reuse = False
    if reuse:
        manifest = old
        history = {_norm(h) for h in old.get("sha256_patched_history", []) if isinstance(h, str)}
    else:
        _atomic_write(bak, original)
        if sha256_file(bak) != sha_original:
            raise OSError("index.js backup verification failed")
        manifest = {"schema": MANIFEST_SCHEMA, "created": _now(), "file": jspatches.JS_NAME,
                    "backup": bak.name, "sha256_original": sha_original,
                    "size_original": len(original)}
        history = set()
    history.add(sha_patched)
    history.discard("")
    manifest.update({"tool_version": __version__, "sha256_patched": sha_patched,
                     "sha256_patched_history": sorted(history), "modules": modules,
                     "updated": _now()})
    _write_json(js_manifest_path(install), manifest)


@dataclass
class _JsRestore:
    outcome: str     # nothing | restored | locked | error
    detail: str = ""
    wrote: bool = False


def _js_text(install: Install) -> str | None:
    """index.js as text, or None if it is missing / unreadable / not UTF-8."""
    try:
        return js_path(install).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _js_hooked(install: Install) -> bool:
    text = _js_text(install)
    return text is not None and (jspatches.BEGIN in text or jspatches.END in text)


def _restore_js(install: Install) -> _JsRestore:
    """Remove our hook from index.js. Prefers the verified backup (byte-exact); falls back to
    cutting the hook out, which is exact too because the hook sits between unique markers."""
    target = js_path(install)
    if not target.is_file():
        return _JsRestore("nothing", "no index.js")
    text = _js_text(install)
    if text is None:
        return _JsRestore("error", "cannot read index.js")
    if jspatches.BEGIN not in text and jspatches.END not in text:
        return _JsRestore("nothing", "index.js is not hooked")
    manifest = _read_json(js_manifest_path(install)) or {}
    bak = js_backup_path(install)
    orig = _norm(manifest.get("sha256_original"))
    unhooked = jspatches.unhook(text).encode("utf-8")
    new_bytes = unhooked
    if orig and orig == sha256_bytes(unhooked) and bak.is_file():
        try:
            data = bak.read_bytes()
            if sha256_bytes(data) == orig:
                new_bytes = data
        except OSError:
            pass
    try:
        _check_writable(target)
        _atomic_write(target, new_bytes)
    except OSError as exc:
        if _is_locked(exc):
            return _JsRestore("locked", f"index.js is in use or access was denied ({exc})")
        return _JsRestore("error", f"cannot restore index.js: {exc}")
    manifest["restored_at"] = _now()
    try:
        _write_json(js_manifest_path(install), manifest)
    except OSError:
        pass
    return _JsRestore("restored", "index.js restored", True)


# ---------------------------------------------------------------------------
# restore
# ---------------------------------------------------------------------------
def restore_report(install: Install) -> RestoreReport:
    """Put the original module (and index.js) back from the verified backups. Needs no license."""
    rep = _restore_native(install)
    if rep.outcome == "missing":
        return rep
    js = _restore_js(install)
    if js.outcome == "nothing":
        return rep
    if js.outcome == "restored":
        # Never upgrade a native failure to success here: a module that is still patched
        # without a backup must stay an error (app.py decides whether it looks patched).
        rep.wrote = rep.wrote or js.wrote
        rep.detail += "; index.js restored"
        return rep
    # the JS restore failed
    if rep.ok or rep.outcome == "no_backup":
        rep.ok, rep.outcome, rep.detail = False, js.outcome, js.detail
    else:
        rep.detail += f"; index.js: {js.detail}"
    return rep


def _restore_native(install: Install) -> RestoreReport:
    """Put the original discord_voice.node back from the verified backup."""
    node = install.voice_node
    rep = RestoreReport(install, ok=False, outcome="error")
    if not node.is_file():
        rep.outcome, rep.detail = "missing", f"voice module not found: {node}"
        return rep
    bak = backup_path(install)
    manifest = read_manifest(install) or {}
    orig = _norm(manifest.get("sha256_original"))
    if not orig or not bak.is_file():
        rep.outcome = "no_backup"
        rep.detail = "no backup found (nothing was patched by this tool, or it was removed)"
        return rep
    try:
        if sha256_file(bak) != orig:
            rep.outcome = "bad_backup"
            rep.detail = "backup does not match the hash in the manifest; refusing to restore it"
            return rep
        cur = sha256_file(node)
    except OSError as exc:
        rep.outcome, rep.detail = "error", f"cannot read: {exc}"
        return rep
    rep.sha_before = cur
    ours = {orig} | {_norm(h) for h in manifest.get("sha256_patched_history", []) if isinstance(h, str)}
    ours.add(_norm(manifest.get("sha256_patched")))
    if cur != orig and cur not in ours:
        rep.outcome = "stale_backup"
        rep.detail = ("the voice module was replaced since it was patched (Discord update); "
                      "the old backup is outdated and was NOT restored")
        return rep

    if cur != orig:
        try:
            _check_writable(node)
            _atomic_write(node, bak.read_bytes())
            rep.sha_after = sha256_file(node)
        except OSError as exc:
            if _is_locked(exc):
                rep.outcome = "locked"
                rep.detail = (f"file is in use or access was denied ({exc}). "
                              "Close Discord completely and try again.")
            else:
                rep.outcome, rep.detail = "error", f"restore failed: {exc}"
            return rep
        if rep.sha_after != orig:
            rep.outcome, rep.detail = "error", "verification failed after restore"
            return rep
        rep.wrote = True
    else:
        rep.sha_after = cur

    manifest["restored_at"] = _now()
    try:
        _write_json(manifest_path(install), manifest)
    except OSError:
        pass
    state = read_state(install)
    if state.pop("last_patched", None) is not None:
        _write_state(install, state)
    rep.ok, rep.outcome = True, "restored"
    rep.detail = "original module restored" if rep.wrote else "module was already original"
    return rep


def restore(install: Install) -> bool:
    return restore_report(install).ok


def purge(install: Install) -> list[Path]:
    """Delete our backup, manifest, temp and state files for ``install`` (used by uninstall).

    Refuses (``ValueError``) while the live module is still patched or partly patched: the
    backup is then the only copy of the original. Returns the files that were removed."""
    state = status(install)["state"]
    if state in ("patched", "partial"):
        raise ValueError(
            f"the voice module is still {state}; restore the original before removing the backup")
    if _js_hooked(install):
        raise ValueError(
            "index.js still carries the stereopatch hook; restore the original before "
            "removing the backup")
    removed: list[Path] = []
    for path in (backup_path(install),
                 install.voice_node.with_name(install.voice_node.name + TMP_SUFFIX),
                 manifest_path(install), state_path(install),
                 js_backup_path(install), js_manifest_path(install),
                 js_path(install).with_name(jspatches.JS_NAME + TMP_SUFFIX)):
        try:
            if path.is_file():
                path.unlink()
                removed.append(path)
        except OSError:
            pass  # best effort: a locked leftover must not fail an uninstall
    return removed


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------
def _js_status(install: Install) -> dict[str, Any]:
    """What index.js looks like: hooked? which modules? is the backup verified?"""
    target, bak = js_path(install), js_backup_path(install)
    manifest = _read_json(js_manifest_path(install))
    info: dict[str, Any] = {
        "path": str(target), "exists": target.is_file(), "hooked": False, "modules": [],
        "backup_present": bak.is_file(), "backup_valid": False,
        "manifest_present": manifest is not None, "problem": None,
    }
    text = _js_text(install)
    if text is not None:
        state = jspatches.inspect(text)
        info["hooked"] = state.hooked
        info["modules"] = sorted(state.modules)
        info["problem"] = state.problem
    orig = _norm((manifest or {}).get("sha256_original"))
    if orig and bak.is_file():
        try:
            info["backup_valid"] = sha256_file(bak) == orig
        except OSError:
            pass
    return info


def _fold_js_state(st: str, js_statuses: list[str]) -> str:
    """Combine the native state with the index.js hook. ``update_needed`` and ``missing`` win:
    they mean the module itself must be dealt with first."""
    if not js_statuses:
        return st
    done = all(s == "already" for s in js_statuses)
    some = any(s == "already" for s in js_statuses)
    if st == "patched":
        return "patched" if done else "partial"
    if st in ("original", "unknown") and some:
        return "partial"
    return st


def status(install: Install, sigs: Iterable[Signature] | None = None,
           js_patches: Iterable[Any] | None = None) -> dict[str, Any]:
    """Describe the install: patched? backup? hashes? ``state`` is one of

    ``missing`` | ``patched`` | ``partial`` | ``original`` | ``update_needed`` | ``unknown``.

    ``update_needed`` means the module was patched before but the live file is now a
    different module (Discord updated), so the old backup no longer applies.
    """
    node, bak = install.voice_node, backup_path(install)
    manifest = read_manifest(install)
    state_file = read_state(install)
    orig = _norm((manifest or {}).get("sha256_original"))
    patched_hashes = {_norm(h) for h in (manifest or {}).get("sha256_patched_history", [])
                      if isinstance(h, str)}
    patched_hashes.add(_norm((manifest or {}).get("sha256_patched")))
    patched_hashes.discard("")

    d: dict[str, Any] = {
        "channel": install.channel,
        "app_version": install.app_version,
        "voice_node": str(node),
        "exists": node.is_file(),
        "size": None,
        "sha256": None,
        "state": "missing",
        "patched": False,
        "backup_present": bak.is_file(),
        "backup_path": str(bak),
        "backup_valid": False,
        "manifest_present": manifest is not None,
        "sha256_original": orig or None,
        "sha256_patched": _norm((manifest or {}).get("sha256_patched")) or None,
        "user_disabled": is_user_disabled(install),
        "update_needed": False,
        "needs_repatch": False,
        "signatures": {},
        "js": _js_status(install),
        "error": None,
    }
    if not d["exists"]:
        return d
    try:
        cur = sha256_file(node)
        d["size"] = node.stat().st_size
        d["sha256"] = cur
        if orig and bak.is_file():
            d["backup_valid"] = sha256_file(bak) == orig
    except OSError as exc:
        d["state"], d["error"] = "unknown", str(exc)
        return d

    # 1) what the manifest says
    if orig:
        if cur in patched_hashes:
            st = "patched"
        elif cur == orig:
            st = "original"
        else:
            st = "update_needed"
    else:
        st = "unknown"

    # 2) what the signatures say (when supplied)
    if sigs is not None:
        try:
            evals = _evaluate(node.read_bytes(), list(sigs), None)
        except OSError as exc:
            evals, d["error"] = [], str(exc)
        d["signatures"] = {e.result.sig_id: e.result.status for e in evals}
        active = [e.result.status for e in evals if e.result.status != "skipped"]
        already = sum(s == "already" for s in active)
        if active and already == len(active):
            st = "patched"
        elif already:
            st = "partial"
        elif st == "patched" and "applied" in active:
            st = "partial"
        elif st == "unknown" and "applied" in active:
            st = "original"
        if js_patches is not None:
            js_results = _evaluate_js(install, js_patches, None, None).results
            for res in js_results:
                d["signatures"][res.sig_id] = res.status
            st = _fold_js_state(st, [r.status for r in js_results if r.status != "skipped"])

    # 3) a module we did not patch, after we patched an older one
    last = state_file.get("last_patched")
    if not orig and st in ("unknown", "original") and isinstance(last, dict) \
            and _norm(last.get("sha256_patched")) != cur:
        st = "update_needed"

    d["state"] = st
    d["patched"] = st == "patched"
    d["update_needed"] = st == "update_needed"
    d["needs_repatch"] = d["update_needed"] and not d["user_disabled"]
    return d
