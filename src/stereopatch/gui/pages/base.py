"""Shared page scaffold: scrollable, max-width column with a page header."""
from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING, Optional

from .. import theme
from ..theme import S
from ..widgets import ScrollFrame, WrapLabel, label

if TYPE_CHECKING:  # pragma: no cover
    from ..app_window import AppWindow


class Page(tk.Frame):
    key = ""
    title = ""
    subtitle = ""
    max_width = 880
    bleed = 0   # logical px of horizontal slack for widgets that draw outside themselves (glow)

    def __init__(self, app: "AppWindow", parent: tk.Misc):
        super().__init__(parent, bg=theme.BG, bd=0, highlightthickness=0)
        self.app = app
        self.scroll = ScrollFrame(self, bg=theme.BG, max_width=self.max_width)
        self.scroll.pack(fill="both", expand=True)
        self.col = tk.Frame(self.scroll.inner, bg=theme.BG, bd=0, highlightthickness=0)
        self.col.pack(fill="x", padx=S(theme.PAD_PAGE - self.bleed), pady=(S(24), S(28)))
        self.head = tk.Frame(self.col, bg=theme.BG)
        self.head.pack(fill="x", pady=(0, S(theme.GAP)), padx=S(self.bleed))
        self.head_left = tk.Frame(self.head, bg=theme.BG)
        self.head_left.pack(side="left", fill="x", expand=True)
        self.head_right = tk.Frame(self.head, bg=theme.BG)
        self.head_right.pack(side="right", anchor="s")
        self.title_label = label(self.head_left, self.title, "display", theme.TEXT, theme.BG)
        self.title_label.pack(fill="x")
        self.subtitle_label: Optional[tk.Label] = None
        if self.subtitle:
            self.subtitle_label = WrapLabel(self.head_left, self.subtitle, "body", theme.TEXT_2, theme.BG)
            self.subtitle_label.pack(fill="x", pady=(S(4), 0))

    def add(self, widget: tk.Misc, gap: int = theme.GAP, **pack) -> None:
        pack.setdefault("fill", "x")
        pack.setdefault("padx", S(self.bleed))
        widget.pack(pady=(0, S(gap)), **pack)

    # lifecycle hooks -------------------------------------------------------
    def on_show(self) -> None:
        """Called every time the page becomes visible."""

    def on_license_changed(self) -> None:
        """Called when the licence state changes."""
