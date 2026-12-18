"""``python -m stereopatch.gui [--demo] [--scenario NAME] [--page NAME]``."""
from __future__ import annotations

import argparse
import sys
from typing import List, Optional


def build_parser(parser: Optional[argparse.ArgumentParser] = None) -> argparse.ArgumentParser:
    from .demo_backend import SCENARIOS

    p = parser or argparse.ArgumentParser(prog="python -m stereopatch.gui",
                                          description="StereoPatch graphical interface")
    p.add_argument("--demo", action="store_true",
                   help="use the in-memory demo backend (makes no real changes)")
    p.add_argument("--scenario", choices=sorted(SCENARIOS), default="licensed",
                   help="demo scenario to start in (implies nothing unless --demo / fallback)")
    p.add_argument("--page", choices=["patch", "license", "log", "about"], default="patch",
                   help="page to open first")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    from .app_window import run

    return run(demo=args.demo, scenario=args.scenario, start_page=args.page)


if __name__ == "__main__":
    sys.exit(main())
