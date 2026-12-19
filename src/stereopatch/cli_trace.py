"""``stereopatch trace on|off|show|clear``: see what Discord sends to the voice engine.

The index.js hook (jspatches.py) can log, for every ``setTransportOptions`` call, the encoder
settings Discord asked for and what the hook changed them to. It only does so while the flag
file ``trace.on`` exists in the StereoPatch folder, and it logs key names plus the encoder
fields - never tokens, addresses or other values. Needs no licence.

Typical use: ``trace on`` -> restart Discord -> join a voice channel -> ``trace show``.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import jspatches

EXIT_OK, EXIT_ERROR = 0, 1


def _paths() -> tuple[Any, Any, Any]:
    d = jspatches.trace_dir()
    return d, d / jspatches.TRACE_FLAG, d / jspatches.TRACE_LOG


def _wants_json(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "json", False))


def _out(args: argparse.Namespace, human: str, data: dict[str, Any]) -> None:
    if _wants_json(args):
        print(json.dumps(data))
    else:
        print(human)


def _cmd_on(args: argparse.Namespace) -> int:
    d, flag, log = _paths()
    try:
        d.mkdir(parents=True, exist_ok=True)
        flag.write_text("on", encoding="utf-8")
    except OSError as exc:
        print(f"cannot enable tracing: {exc}", file=sys.stderr)
        return EXIT_ERROR
    _out(args, f"Tracing is ON.\n  log file: {log}\n"
               "Restart Discord (if the patch was just applied), join a voice channel, then run "
               "`stereopatch trace show`.", {"tracing": True, "log": str(log)})
    return EXIT_OK


def _cmd_off(args: argparse.Namespace) -> int:
    _d, flag, log = _paths()
    try:
        existed = flag.is_file()
        if existed:
            flag.unlink()
    except OSError as exc:
        print(f"cannot disable tracing: {exc}", file=sys.stderr)
        return EXIT_ERROR
    _out(args, "Tracing is OFF." + (f" (the log is kept: {log})" if log.is_file() else ""),
         {"tracing": False, "was_on": existed, "log": str(log)})
    return EXIT_OK


def _cmd_clear(args: argparse.Namespace) -> int:
    _d, _flag, log = _paths()
    try:
        existed = log.is_file()
        if existed:
            log.unlink()
    except OSError as exc:
        print(f"cannot delete the log: {exc}", file=sys.stderr)
        return EXIT_ERROR
    _out(args, "Log deleted." if existed else "There was no log.", {"cleared": existed})
    return EXIT_OK


def _field(snap: dict[str, Any], key: str) -> Any:
    enc = snap.get("audioEncoder")
    if key in ("channels", "rate", "freq", "pacsize"):
        return enc.get(key) if isinstance(enc, dict) else None
    return snap.get(key)


def _summarise(rec: dict[str, Any]) -> str:
    before, after = rec.get("before") or {}, rec.get("after") or {}

    def pair(key: str) -> str:
        b, a = _field(before, key), _field(after, key)
        return f"{b}" if b == a else f"{b} -> {a}"

    parts = [f"channels {pair('channels')}", f"encoder rate {pair('rate')}",
             f"voice bitrate {pair('encodingVoiceBitRate')}", f"fec {pair('fec')}",
             f"packetLoss {pair('packetLossRate')}"]
    return f"{rec.get('t', '?')}  " + ", ".join(parts)


def _read_records(log: Any) -> list[dict[str, Any]]:
    records = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict):
            records.append(rec)
    return records


def _cmd_show(args: argparse.Namespace) -> int:
    _d, flag, log = _paths()
    tracing = flag.is_file()
    if not log.is_file():
        _out(args, ("Tracing is ON but nothing was logged yet. " if tracing else "Tracing is OFF and there is no log. ")
             + "Run `stereopatch trace on`, restart Discord and join a voice channel.",
             {"tracing": tracing, "records": []})
        return EXIT_OK
    records = _read_records(log)[-max(1, args.lines):]
    if _wants_json(args):
        print(json.dumps({"tracing": tracing, "log": str(log), "records": records}))
        return EXIT_OK
    print(f"Tracing is {'ON' if tracing else 'OFF'}; log: {log}")
    if not records:
        print("The log has no readable records yet.")
    for rec in records:
        print(_summarise(rec))
        if args.raw:
            print("   before:", json.dumps(rec.get("before")))
            print("   after :", json.dumps(rec.get("after")))
    if records:
        print("\n'channels 1 -> 2' means the hook changed it; a bare number means Discord already sent "
              "that value.")
    return EXIT_OK


def register(sub: Any) -> argparse.ArgumentParser:
    """Add the ``trace`` subcommand to an argparse subparsers object."""
    parser = sub.add_parser("trace", help="log and show what Discord sends to the voice engine "
                                          "(no licence needed)")
    actions = parser.add_subparsers(dest="trace_action", metavar="ACTION", required=True)

    def add(name: str, func: Any, help_text: str) -> argparse.ArgumentParser:
        p = actions.add_parser(name, help=help_text)
        p.set_defaults(func=func)
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                       help="machine-readable output")
        return p

    add("on", _cmd_on, "start logging (creates the trace.on flag file)")
    add("off", _cmd_off, "stop logging (the log is kept)")
    show = add("show", _cmd_show, "print the latest logged encoder settings")
    show.add_argument("--lines", type=int, default=10, help="how many records to show (default 10)")
    show.add_argument("--raw", action="store_true", help="also print the full before/after snapshots")
    add("clear", _cmd_clear, "delete the log")
    return parser
