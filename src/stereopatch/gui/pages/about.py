"""About page: version, ToS warning, how it behaves; demo scenario picker in demo mode."""
from __future__ import annotations

import tkinter as tk

from PIL import ImageTk

from .. import render, theme
from ..theme import S
from ..widgets import Card, ChipGroup, Pill, WrapLabel, label
from .base import Page

TOS_TITLE = "Modding Discord violates its Terms of Service"
TOS_BODY = ("Changing the Discord client can get an account warned or banned. Use an alternate account, "
            "never your main one. You use this tool at your own risk.")

POINTS = (
    ("Reversible", "The original voice module is backed up before anything is written. Restore is always one click."),
    ("Licensed", "Patching needs a developer-issued key that is checked on this PC. Turning off and restoring never need one."),
    ("Careful", "Every signature must match exactly once or nothing is written. Unverified changes are labelled."),
    ("Offline", "This app never connects to the internet."),
)


class AboutPage(Page):
    key = "about"
    title = "About"
    subtitle = ""

    def __init__(self, app, parent):
        super().__init__(app, parent)
        from .. import __version__

        # brand row
        brand = tk.Frame(self.col, bg=theme.BG)
        brand.pack(fill="x", pady=(0, S(theme.GAP)))
        self._logo = ImageTk.PhotoImage(render.logo_mark(S(72)))
        tk.Label(brand, image=self._logo, bg=theme.BG, bd=0).pack(side="left", padx=(0, S(18)))
        col = tk.Frame(brand, bg=theme.BG)
        col.pack(side="left")
        label(col, "StereoPatch", "title", theme.TEXT, theme.BG).pack(fill="x")
        label(col, "Discord voice module patcher", "body", theme.TEXT_2, theme.BG).pack(fill="x", pady=(S(2), S(8)))
        Pill(col, f"Version {__version__}", "accent", bg=theme.BG, dot=False, height=24).pack(anchor="w")

        # ToS warning
        warn = Card(self.col, pad=20, pad_y=18, fill=theme.SURFACE, border=theme.mix(theme.BORDER, theme.WARN, 0.4),
                    accent=theme.WARN)
        wb = warn.body
        top = tk.Frame(wb, bg=theme.SURFACE)
        top.pack(fill="x")
        self._warn_icon = ImageTk.PhotoImage(render.icon("alert", S(22), theme.WARN))
        tk.Label(top, image=self._warn_icon, bg=theme.SURFACE, bd=0).pack(side="left", padx=(S(4), S(12)))
        label(top, TOS_TITLE, "heading", theme.WARN, theme.SURFACE).pack(side="left")
        WrapLabel(wb, TOS_BODY, "body", theme.TEXT_2, theme.SURFACE).pack(fill="x", pady=(S(8), 0), padx=(S(4), 0))
        self.add(warn)

        # principles
        card = Card(self.col, pad=20, pad_y=16)
        for i, (head, text) in enumerate(POINTS):
            row = tk.Frame(card.body, bg=theme.SURFACE)
            row.pack(fill="x", pady=(0 if i == 0 else S(12), 0))
            label(row, head, "body_bold", theme.TEXT, theme.SURFACE, width=10).pack(side="left", anchor="n")
            WrapLabel(row, text, "body", theme.TEXT_2, theme.SURFACE).pack(side="left", fill="x", expand=True)
        self.add(card)

        # demo controls
        if app.backend.demo:
            from ..demo_backend import SCENARIOS

            demo = Card(self.col, pad=20, pad_y=16, fill=theme.SURFACE, border=theme.mix(theme.BORDER, theme.CYAN, 0.35))
            label(demo.body, "Demo mode", "heading", theme.CYAN, theme.SURFACE).pack(fill="x")
            WrapLabel(demo.body, "Nothing here touches Discord or your disk. Switch scenario to preview each state.",
                      "label", theme.TEXT_3, theme.SURFACE).pack(fill="x", pady=(S(3), S(10)))
            names = list(SCENARIOS)
            self._names = names
            self.chip_rows = []
            for chunk in (names[:4], names[4:]):
                grp = ChipGroup(demo.body, lambda i, c=chunk: self._pick(c[i]), bg=theme.SURFACE)
                grp.set_items(chunk, chunk.index(app.backend.scenario) if app.backend.scenario in chunk else -1)
                grp.pack(fill="x", pady=(0, S(4)), anchor="w")
                self.chip_rows.append((chunk, grp))
            self.add(demo)

    def _pick(self, name: str) -> None:
        self.app.set_demo_scenario(name)
        for chunk, grp in self.chip_rows:
            grp.index = chunk.index(name) if name in chunk else -1
            grp._style()
