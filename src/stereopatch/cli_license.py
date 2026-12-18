"""``license`` subcommand: machine-id, status, install, remove.

The core CLI loads this by importing ``stereopatch.cli_license`` and calling
``register(sub)`` with the top-level subparsers object. Every action sets
``func=callable(args) -> int`` (0 ok, 3 license problem).
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import license as lic

EXIT_OK = 0
EXIT_LICENSE = 3


def _wants_json(args: argparse.Namespace) -> bool:
    return bool(getattr(args, "json", False))


def _result_dict(result: lic.LicenseResult) -> dict[str, Any]:
    return {
        "valid": result.valid,
        "reason": result.reason,
        "licensee": result.licensee,
        "features": list(result.features),
        "expires": result.expires,
        "token_id": result.token_id,
    }


def _cmd_machine_id(args: argparse.Namespace) -> int:
    mid = lic.machine_id()
    if _wants_json(args):
        print(json.dumps({"machine_id": mid}))
    else:
        print(mid)
    return EXIT_OK


def _cmd_status(args: argparse.Namespace) -> int:
    result = lic.current_license()
    mid = lic.machine_id()
    if _wants_json(args):
        print(json.dumps({"machine_id": mid, "license_file": str(lic.license_path()), **_result_dict(result)}))
    else:
        print(f"Machine id : {mid}")
        print(f"Status     : {'VALID' if result.valid else 'NOT LICENSED'}")
        print(f"Detail     : {result.reason}")
        if result.licensee:
            print(f"Licensee   : {result.licensee}")
            print(f"Features   : {', '.join(result.features) or '(none)'}")
            print(f"Expiry     : {lic.format_expiry(result.expires)}")
        print(f"Key file   : {lic.license_path()}")
    return EXIT_OK if result.valid else EXIT_LICENSE


def _cmd_install(args: argparse.Namespace) -> int:
    result = lic.verify_token(args.token, lic.machine_id())
    if not result.valid:
        if _wants_json(args):
            print(json.dumps({"installed": False, **_result_dict(result)}))
        else:
            print(f"License key rejected: {result.reason}", file=sys.stderr)
        return EXIT_LICENSE
    lic.save_token(args.token)
    if _wants_json(args):
        print(json.dumps({"installed": True, "license_file": str(lic.license_path()), **_result_dict(result)}))
    else:
        print(f"License installed. {result.reason}")
        print(f"Stored at {lic.license_path()}")
    return EXIT_OK


def _cmd_remove(args: argparse.Namespace) -> int:
    removed = lic.remove_token()
    if _wants_json(args):
        print(json.dumps({"removed": removed}))
    else:
        print("License removed." if removed else "No license was installed.")
    return EXIT_OK


def register(sub: Any) -> argparse.ArgumentParser:
    """Add the ``license`` subcommand to an argparse subparsers object."""
    parser = sub.add_parser("license", help="show machine id, install or remove a license key")
    actions = parser.add_subparsers(dest="license_action", metavar="ACTION", required=True)

    def add(name: str, func: Any, help_text: str) -> argparse.ArgumentParser:
        p = actions.add_parser(name, help=help_text)
        p.set_defaults(func=func)
        # SUPPRESS: never clobber a --json given (or defaulted) at a higher parser level.
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="machine-readable output")
        return p

    add("machine-id", _cmd_machine_id, "print this machine's id (send it to the developers to get a key)")
    add("status", _cmd_status, "show the current license state")
    add("install", _cmd_install, "verify a license key and store it").add_argument(
        "token", help="license key text from the developers"
    )
    add("remove", _cmd_remove, "delete the stored license key")
    return parser
