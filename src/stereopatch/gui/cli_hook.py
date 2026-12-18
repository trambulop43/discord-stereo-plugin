"""CLI integration: ``register(sub)`` adds a ``gui`` subcommand.

The core ``cli.py`` owns the parser; it only needs::

    from stereopatch.gui import cli_hook
    cli_hook.register(subparsers)

and then dispatches with ``args.func(args)`` (returns a process exit code).
"""
from __future__ import annotations

import argparse
from typing import Any


def run_gui(args: argparse.Namespace) -> int:
    """Launch the window. Exit code 0 on normal close."""
    from .app_window import run

    return run(
        demo=bool(getattr(args, "demo", False)),
        scenario=getattr(args, "scenario", "licensed") or "licensed",
        start_page=getattr(args, "page", "patch") or "patch",
    )


def register(sub: Any) -> argparse.ArgumentParser:
    """Add the ``gui`` subcommand to an argparse subparsers object."""
    from .__main__ import build_parser

    parser = sub.add_parser("gui", help="open the graphical interface",
                            description="Open the StereoPatch graphical interface.")
    build_parser(parser)
    parser.set_defaults(func=run_gui)
    return parser
