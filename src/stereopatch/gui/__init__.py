"""StereoPatch GUI (Tk canvas widgets rendered with Pillow; glass look).

Importing this package is cheap: Tk is only touched when a window is created.
Run it with ``python -m stereopatch.gui`` (add ``--demo`` for a no-changes demo).
"""
from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["launch", "__version__"]


def launch(demo: bool = False, scenario: str = "licensed", page: str = "patch") -> int:
    """Open the GUI window and block until it is closed."""
    from .app_window import run

    return run(demo=demo, scenario=scenario, start_page=page)
