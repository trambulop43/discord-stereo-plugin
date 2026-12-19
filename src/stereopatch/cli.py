"""Command line: ``python -m stereopatch <scan|status|patch|restore> [flags]``.

Exit codes: 0 ok, 1 other error, 2 no installs, 3 license, 4 signature problem,
5 Discord running / module locked.

Other branches add subcommands (license, install, uninstall, repatch, gui) through
``register(sub)`` hooks discovered by :func:`_load_extensions`; missing ones are skipped.
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from typing import Any, Callable

from . import __version__, app, engine, signatures

EXIT_OK, EXIT_ERROR, EXIT_NO_INSTALLS, EXIT_LICENSE, EXIT_SIGNATURE, EXIT_RUNNING = 0, 1, 2, 3, 4, 5

EXTENSION_MODULES = ["cli_license", "cli_trace", "selfinstall", "gui.cli_hook"]

_PATCH_EXIT = {
    engine.OUTCOME_APPLIED: EXIT_OK,
    engine.OUTCOME_ALREADY: EXIT_OK,
    engine.OUTCOME_PARTIAL: EXIT_SIGNATURE,
    engine.OUTCOME_SIGNATURE_PROBLEM: EXIT_SIGNATURE,
    engine.OUTCOME_NO_SIGNATURES: EXIT_SIGNATURE,
    engine.OUTCOME_LOCKED: EXIT_RUNNING,
    engine.OUTCOME_DISCORD_RUNNING: EXIT_RUNNING,
    engine.OUTCOME_ERROR: EXIT_ERROR,
}


class _Parser(argparse.ArgumentParser):
    """Usage errors exit 1 (argparse's default 2 would clash with 'no installs')."""

    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"{self.prog}: error: {message}\n")


# ---------------------------------------------------------------------------
# output helpers
# ---------------------------------------------------------------------------
def _say(args: argparse.Namespace, text: str = "") -> None:
    if not getattr(args, "silent", False) and not getattr(args, "json", False):
        print(text)


def _err(text: str) -> None:
    print(text, file=sys.stderr)


def _emit_json(obj: dict[str, Any]) -> None:
    print(json.dumps(obj, indent=2, sort_keys=True))


def _fail(args: argparse.Namespace, code: int, message: str, **extra: Any) -> int:
    if getattr(args, "json", False):
        _emit_json({"ok": False, "exit_code": code, "error": message, **extra})
    else:
        _err(f"error: {message}")
    return code


def _worst(codes: list[int]) -> int:
    for code in (EXIT_RUNNING, EXIT_SIGNATURE, EXIT_ERROR):
        if code in codes:
            return code
    return EXIT_OK


def _label(inst: Any) -> str:
    return f"[{inst.channel} {inst.app_version}]"


def _select_installs(args: argparse.Namespace) -> list:
    installs = app.list_installs()
    channels = getattr(args, "channel", None)
    if channels:
        wanted = {c.lower() for c in channels}
        installs = [i for i in installs if i.channel.lower() in wanted]
    return installs


def _no_installs(args: argparse.Namespace) -> int:
    return _fail(args, EXIT_NO_INSTALLS, "no Discord installation with a voice module found",
                 installs=[])


def _parse_features(text: str | None) -> set[str] | None:
    if text is None or text.strip().lower() in ("", "all"):
        return None
    return engine.normalize_features(text.split(","))


def _prompt(message: str) -> Callable[[], bool]:
    def ask() -> bool:
        try:
            answer = input(f"{message} [y/N] ")
        except EOFError:
            return False
        return answer.strip().lower() in ("y", "yes")
    return ask


def _consent(args: argparse.Namespace, message: str) -> tuple[bool, Callable[[], bool] | None]:
    """(close_discord, confirm) for run_patch/run_restore based on --yes / interactivity."""
    if getattr(args, "yes", False):
        return True, None  # --yes: caller already consented
    interactive = (sys.stdin is not None and sys.stdin.isatty()
                   and not getattr(args, "silent", False) and not getattr(args, "json", False))
    if interactive:
        return True, _prompt(message)
    return False, None


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------
def cmd_scan(args: argparse.Namespace) -> int:
    installs = _select_installs(args)
    if not installs:
        return _no_installs(args)
    if args.json:
        _emit_json({"ok": True, "installs": [i.to_dict() for i in installs]})
    else:
        _say(args, f"Found {len(installs)} Discord install(s):")
        for i in installs:
            _say(args, f"  {_label(i)} {i.voice_node}")
    return EXIT_OK


def cmd_status(args: argparse.Namespace) -> int:
    installs = _select_installs(args)
    if not installs:
        return _no_installs(args)
    statuses = [app.get_status(i) for i in installs]
    if args.json:
        _emit_json({"ok": True, "installs": statuses})
        return EXIT_OK
    for st in statuses:
        _say(args, f"[{st['channel']} {st['app_version']}] {st['voice_node']}")
        _say(args, f"  state        : {st['state']}"
                   + ("  (turned off by user)" if st["user_disabled"] else ""))
        _say(args, f"  backup       : {'present' if st['backup_present'] else 'none'}"
                   + (" (verified)" if st["backup_valid"] else ""))
        _say(args, f"  sha256       : {st['sha256']}")
        js = st.get("js") or {}
        _say(args, "  index.js     : "
                   + (f"hooked ({', '.join(js.get('modules') or [])})" if js.get("hooked") else "not hooked")
                   + (" (backup verified)" if js.get("backup_valid") else ""))
        for sid, sstat in sorted(st["signatures"].items()):
            _say(args, f"  signature    : {sid}: {sstat}")
        if st.get("signature_error"):
            _say(args, f"  signatures   : ERROR {st['signature_error']}")
    return EXIT_OK


def cmd_patch(args: argparse.Namespace) -> int:
    installs = _select_installs(args)
    if not installs:
        return _no_installs(args)
    features = _parse_features(args.features)
    close, confirm = (False, None) if args.dry_run else _consent(
        args, "Discord is running. Close it now?")
    reports = []
    for inst in installs:
        report = app.run_patch(inst, features, close_discord=close,
                               dry_run=args.dry_run, confirm=confirm,
                               only=getattr(args, "only", None))
        reports.append(report)
    codes = [_PATCH_EXIT.get(r.outcome, EXIT_ERROR) for r in reports]
    code = _worst(codes)
    if args.json:
        _emit_json({"ok": code == EXIT_OK, "exit_code": code, "dry_run": args.dry_run,
                    "reports": [r.to_dict() for r in reports]})
        return code
    for r in reports:
        verb = f"{'DRY RUN: ' if r.dry_run else ''}{r.outcome}"
        _say(args, f"{_label(r.install)} {verb}")
        for res in r.results:
            offs = f" @ {', '.join(f'0x{o:X}' for o in res.offsets)}" if res.offsets else ""
            _say(args, f"    {res.sig_id}: {res.status}{offs}")
        if r.backup:
            _say(args, f"    backup: {r.backup}")
        if r.error:
            _err(f"{_label(r.install)} {r.error}")
        if r.outcome in (engine.OUTCOME_LOCKED, engine.OUTCOME_DISCORD_RUNNING) and not args.yes:
            _err("hint: re-run with --yes to close Discord automatically.")
    return code


def cmd_restore(args: argparse.Namespace) -> int:
    installs = _select_installs(args)
    if not installs:
        return _no_installs(args)
    close, confirm = _consent(args, "Discord is running. Close it now?")
    reports = [app.run_restore_report(i, close_discord=close, confirm=confirm) for i in installs]
    codes = []
    for r in reports:
        if r.ok:
            codes.append(EXIT_OK)
        elif r.outcome in ("locked", engine.OUTCOME_DISCORD_RUNNING):
            codes.append(EXIT_RUNNING)
        else:
            codes.append(EXIT_ERROR)
    code = _worst(codes)
    if args.json:
        _emit_json({"ok": code == EXIT_OK, "exit_code": code,
                    "reports": [r.to_dict() for r in reports]})
        return code
    for r in reports:
        _say(args, f"{_label(r.install)} {r.outcome}: {r.detail}")
        if not r.ok:
            _err(f"{_label(r.install)} {r.outcome}: {r.detail}")
    return code


# ---------------------------------------------------------------------------
# parser / extensions / main
# ---------------------------------------------------------------------------
def _add_common(parser: argparse.ArgumentParser, *, top: bool) -> None:
    """--json/--silent/--yes. On subparsers the default is suppressed so values given
    before the subcommand are not overwritten."""
    d = (lambda v: v) if top else (lambda v: argparse.SUPPRESS)
    parser.add_argument("--json", action="store_true", default=d(False),
                        help="machine-readable output (JSON on stdout)")
    parser.add_argument("--silent", action="store_true", default=d(False),
                        help="no normal output and no prompts (errors still go to stderr)")
    parser.add_argument("--yes", "-y", action="store_true", default=d(False),
                        help="consent to closing Discord when the patcher needs it")


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="stereopatch",
                     description="Discord voice module patcher (stereo / bitrate / filters).")
    parser.add_argument("--version", action="version", version=f"stereopatch {__version__}")
    _add_common(parser, top=True)
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    def add(name: str, help_: str, func: Callable[[argparse.Namespace], int]) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_, description=help_)
        _add_common(p, top=False)
        p.add_argument("--channel", action="append", choices=["Stable", "PTB", "Canary"],
                       type=lambda s: s.capitalize() if s.lower() != "ptb" else "PTB",
                       help="limit to a channel (repeatable); default: all installs")
        p.set_defaults(func=func)
        return p

    add("scan", "list Discord installs that have a voice module", cmd_scan)
    add("status", "show patch / backup state of each install", cmd_status)
    p = add("patch", "patch the voice module (requires a license)", cmd_patch)
    p.add_argument("--dry-run", action="store_true", help="show what would change; write nothing")
    p.add_argument("--features", metavar="LIST",
                   help=f"comma list of {','.join(signatures.FEATURES)}: every signature of those "
                        "features (default: the default set, which leaves out opt-in "
                        "signatures such as the bitrate floor and noise suppression)")
    p.add_argument("--only", metavar="IDS",
                   help="comma list of exact signature ids to apply, native or js-* (overrides "
                        "--features); use it to bisect a bad patch")
    add("restore", "restore the original voice module and keep the patch off (no license needed)",
        cmd_restore)

    _load_extensions(sub)
    return parser


def _debug(msg: str) -> None:
    if os.environ.get("STEREOPATCH_DEBUG"):
        _err(f"[stereopatch] {msg}")


def _load_extensions(sub: Any) -> None:
    """Let other modules add subcommands: each calls ``module.register(sub)``."""
    for name in EXTENSION_MODULES:
        try:
            module = importlib.import_module("stereopatch." + name)
        except ImportError as exc:
            _debug(f"extension {name} skipped: {exc}")
            continue
        register = getattr(module, "register", None)
        if register is None:
            continue
        try:
            register(sub)
        except Exception as exc:  # a broken extension must not break the core commands
            _debug(f"extension {name} failed to register: {exc!r}")


def _is_license_error(exc: BaseException) -> bool:
    if isinstance(exc, app.GateUnavailableError):
        return True
    return any(cls.__name__ == "LicenseError" for cls in type(exc).__mro__)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # --help / --version / usage error
        code = exc.code
        return code if isinstance(code, int) else (EXIT_OK if code is None else EXIT_ERROR)
    func = getattr(args, "func", None)
    if func is None:
        parser.print_help(sys.stderr)
        return EXIT_ERROR
    try:
        return int(func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        if _is_license_error(exc):
            return _fail(args, EXIT_LICENSE, str(exc) or "a valid license is required")
        if isinstance(exc, signatures.SignatureError):
            return _fail(args, EXIT_SIGNATURE, f"signature problem: {exc}")
        if os.environ.get("STEREOPATCH_DEBUG"):
            raise
        return _fail(args, EXIT_ERROR, f"{type(exc).__name__}: {exc}")
