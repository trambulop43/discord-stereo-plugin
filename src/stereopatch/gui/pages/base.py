"""Shared page scaffold: scrollable, centred column on the glass backdrop, with a page header."""
from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING, Optional

from .. import theme
from ..theme import S
from ..widgets import Box, Card, GlassLabel, ScrollFrame, WrapLabel, label

if TYPE_CHECKING:  # pragma: no cover
    from ..app_window import AppWindow


class Page(tk.Frame):
    key = ""
    title = ""
    subtitle = ""
    max_width = 880
    bleed = 10   # logical px: the transparent margin glass cards / glow buttons carry around themselves

    def __init__(self, app: "AppWindow", parent: tk.Misc):
        super().__init__(parent, bg=theme.BG, bd=0, highlightthickness=0)
        self.app = app
        self.scroll = ScrollFrame(self, app.backdrop)
        self.scroll.pack(fill="both", expand=True)
        self._gutter = 0
        self.col = Box(self.scroll.inner, bg=theme.BG, slack=(S(320), S(600)))
        self.col.pack(fill="x", padx=S(theme.PAD_PAGE - self.bleed), pady=(S(26), S(30)))
        self.scroll.canvas.bind("<Configure>", self._centre, add="+")
        self.head = Box(self.col, bg=theme.BG)
        self.head.pack(fill="x", pady=(0, S(theme.GAP)), padx=S(self.bleed))
        self.head_left = Box(self.head, bg=theme.BG)
        self.head_left.pack(side="left", fill="x", expand=True)
        self.head_right = Box(self.head, bg=theme.BG)
        self.head_right.pack(side="right", anchor="s")
        self.title_label = label(self.head_left, self.title, "display", theme.TEXT, theme.BG)
        self.title_label.pack(fill="x")
        self.subtitle_label: Optional[GlassLabel] = None
        if self.subtitle:
            self.subtitle_label = WrapLabel(self.head_left, self.subtitle, "body", theme.TEXT_2, theme.BG)
            self.subtitle_label.pack(fill="x", pady=(S(4), 0))

    def _centre(self, e: tk.Event) -> None:
        """Keep the column at most ``max_width`` wide and centred (gutters grow with the window)."""
        extra = max(0, (e.width - S(self.max_width)) // 2)
        if extra != self._gutter:
            self._gutter = extra
            self.col.pack_configure(padx=S(theme.PAD_PAGE - self.bleed) + extra)

    def add(self, widget: tk.Misc, gap: int = theme.GAP, **pack) -> None:
        """Pack a block into the column. Glass cards already carry shadow margins, which count
        towards the visual gap; other blocks get the page bleed as side padding so their edges line
        up with the visible card edge."""
        pack.setdefault("fill", "x")
        if isinstance(widget, Card) and widget.kind == "glass":
            pack.setdefault("padx", 0)
            below = max(0, S(gap) - widget.m[1] - widget.m[3])
        else:
            pack.setdefault("padx", S(self.bleed))
            below = S(gap)
        widget.pack(pady=(0, below), **pack)

    # lifecycle hooks -------------------------------------------------------
    def on_show(self) -> None:
        """Called every time the page becomes visible."""

    def on_license_changed(self) -> None:
        """Called when the licence state changes."""
