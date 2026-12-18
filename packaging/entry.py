"""PyInstaller entry point shared by both executables (see stereopatch.spec).

* ``StereoPatch.exe``     console build: CLI and scripted deployment (real exit codes, y/N prompts)
* ``StereoPatchGUI.exe``  windowed build: no console window; opens the GUI when started without
                          arguments, and is what the logon task runs (``repatch --silent``)

Do NOT add an ``__init__.py`` to this directory: it is named ``packaging`` and must not shadow the
``packaging`` library that customtkinter and PyInstaller import.
"""
from __future__ import annotations

import multiprocessing
import os
import sys
from pathlib import Path


def _is_windowed_build() -> bool:
    return Path(sys.executable).stem.lower().endswith("gui")


def _ensure_streams() -> None:
    # A windowed exe has no console: sys.stdout/sys.stderr are None and argparse/print would crash.
    # sys.stdin is left alone on purpose: None there tells selfinstall to use a message box.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def main() -> int:
    multiprocessing.freeze_support()
    _ensure_streams()
    argv = sys.argv[1:]
    if not argv and _is_windowed_build():
        argv = ["gui"]
    try:
        from stereopatch.cli import main as cli_main
    except ModuleNotFoundError as exc:
        if exc.name != "stereopatch.cli":
            raise
        # Pre-integration build: the core CLI is not merged yet. Expose the self-install commands only.
        print("note: stereopatch.cli is not part of this build; only install/uninstall/repatch are available.",
              file=sys.stderr)
        from stereopatch.selfinstall import main as cli_main
    return int(cli_main(argv) or 0)


if __name__ == "__main__":
    sys.exit(main())
